"""Builds the USDA SNAP-QCS variable-length upload file from reviews a staff member enters.

The field catalog is USDA's SNAP-QCS database version 10.18 schema
(https://snapqcs.fns.usda.gov/Get380Schema.aspx). Active cases use the FNS-380 and
FNS-380-1 forms; negative cases use the FNS-245 form. Each request is checked against the
official field list, field lengths and FNS-245 code rules, and nothing is stored.
"""

from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "data" / "snap_qcs_schema_10_18.json"
MAX_EXPORT_REQUEST_BYTES = 1_048_576
_STATE_NAME = re.compile(r"^[A-Za-z][A-Za-z .,'-]{0,63}$")


class QCExportField(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    field_id: str = Field(min_length=1, max_length=120)
    value: str = Field(max_length=MAX_EXPORT_REQUEST_BYTES)
    row_index: int | None = Field(default=None, ge=0, le=99)


class QCExportReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_number: str = Field(pattern=r"^[0-9]{6}$")
    prior_fns_approval_confirmed: bool = False
    fields: list[QCExportField] = Field(min_length=1)


class QCExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)

    case_type: Literal["Active", "Negative"]
    fiscal_year: str = Field(pattern=r"^[0-9]{4}$")
    state_fips: str = Field(pattern=r"^[0-9]{2}$")
    state_name: str = Field(min_length=1, max_length=64)
    reviews: list[QCExportReview] = Field(min_length=1)


class QCExportValidationError(ValueError):
    def __init__(self, issues: list[str]) -> None:
        self.issues = issues
        super().__init__("The SNAP-QCS export needs corrections.")


@lru_cache(maxsize=1)
def _schema() -> dict[str, Any]:
    catalog: dict[str, Any] = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return catalog


def snap_qcs_schema(case_type: Literal["Active", "Negative"]) -> dict[str, Any]:
    """Returns the current official field catalog, without household data."""
    allowed_forms = {"380", "380-1"} if case_type == "Active" else {"245"}
    catalog = _schema()
    instruction_sources = (
        [
            {
                "title": "FNS-380 instructions",
                "url": "https://snapqcs.fns.usda.gov/Welcome/Doc/FNS380WithInstructions.pdf",
            },
            {
                "title": "FNS-380-1 Active Review Schedule",
                "url": "https://snapqcs.fns.usda.gov/Welcome/Doc/FNS380-1WithInstructions.pdf",
            },
        ]
        if case_type == "Active"
        else [
            {
                "title": "FNS-245 Negative Review Schedule instructions",
                "url": "https://snapqcs.fns.usda.gov/Welcome/Doc/FNS-245WithInstructions.pdf",
            },
        ]
    )
    return {
        "source": catalog["source"],
        "source_url": catalog["source_url"],
        "database_version": catalog["database_version"],
        "generated_date": catalog["generated_date"],
        "case_type": case_type,
        "instruction_sources": instruction_sources,
        "fields": [
            field for field in catalog["fields"]
            if field["form"] in allowed_forms
        ],
    }


def _required_fields(case_type: str, values: dict[str, str]) -> list[str]:
    if case_type == "Active":
        return [
            "380.A.CaseNumber",
            "380.A.LAC",
            "380.A.SampleMonth",
            "380.D.Disposition",
            "380.D. Allotment",
            "380.D.Finding",
        ]

    disposition = values.get("245.10a")
    required = ["245.2", "245.3", "245.4", "245.7", "245.8", "245.9", "245.10a"]
    if disposition == "2":
        required.append("245.10b")
    elif disposition == "1":
        required.extend(
            [
                "245.11", "245.12a", "245.12b", "245.13",
                "245.14a", "245.14b", "245.14c", "245.14d",
                "245.15a", "245.15b", "245.15c", "245.15d",
                "245.16a", "245.16c",
                "245.19.1", "245.20.1",
            ]
        )
        if values.get("245.11") == "2":
            required.extend(("245.17.1", "245.18.1"))
        if values.get("245.13") in {"1", "3"}:
            required.append("245.6")
        if values.get("245.16a") in {"2", "3"}:
            required.append("245.16b")
        if values.get("245.16c") == "2":
            required.append("245.16d")
        required.append("245.V")
    return required


def _is_narrative_field(metadata: dict[str, Any]) -> bool:
    return metadata["id"] == "245.V" or "narrative" in metadata["label"].lower()


_FNS245_CODES: dict[str, set[str]] = {
    "245.10a": {"1", "2", "3", "4"},
    "245.10b": {f"{number:02d}" for number in range(1, 13)},
    "245.11": {"1", "2"},
    "245.12a": {f"{number:02d}" for number in range(35)} | {"99"},
    "245.12b": {"1", "2", "3"},
    "245.13": {"1", "2", "3", "4"},
    "245.14a": {"1", "2", "3"},
    "245.14b": {"1", "2", "3"},
    "245.14c": {f"{number:02d}" for number in range(35)} | {"99"},
    "245.14d": {"11", "12", "21", "22", "99"},
    "245.15a": {"1", "2", "3"},
    "245.15b": {"1", "2", "3"},
    "245.15c": {"1", "2", "3"},
    "245.15d": {"1", "2", "3"},
    "245.16a": {"1", "2", "3"},
    "245.16c": {"1", "2", "3"},
}


def _validate_fns245_review(
    review_number: int,
    review: QCExportReview,
    present: set[str],
    values: dict[str, str],
) -> list[str]:
    issues: list[str] = []
    prefix = f"Review {review_number}"
    for field_id, allowed in _FNS245_CODES.items():
        value = values.get(field_id)
        if value is not None and value not in allowed:
            issues.append(f"{prefix} field {field_id} has an unsupported USDA code.")

    for field_id in ("245.16b", "245.16d"):
        value = values.get(field_id)
        if value is not None and (not value.isdigit() or not 1 <= int(value) <= 99):
            issues.append(f"{prefix} field {field_id} must be a day count from 1 to 99.")
    if values.get("245.10b") == "11" and not review.prior_fns_approval_confirmed:
        issues.append(f"{prefix} NSTR reason 11 requires confirmation of prior FNS approval.")

    for number in (1, 2, 3):
        element_id = f"245.17.{number}"
        nature_id = f"245.18.{number}"
        element_present = element_id in present
        nature_present = nature_id in present
        if element_present != nature_present:
            issues.append(
                f"{prefix} must supply both {element_id} and {nature_id} for each variance."
            )
        for field_id in (element_id, nature_id):
            value = values.get(field_id)
            if value is not None and not re.fullmatch(r"[0-9]{3}", value):
                issues.append(f"{prefix} field {field_id} must be a three-digit code.")

    disposition = values.get("245.10a")
    if disposition == "3":
        if not review.prior_fns_approval_confirmed:
            issues.append(f"{prefix} disposition 3 requires confirmation of prior FNS approval.")
        if "245.10b" in present:
            issues.append(f"{prefix} disposition 3 cannot include an NSTR reason.")
    elif disposition == "4":
        if "245.10b" in present:
            issues.append(f"{prefix} disposition 4 cannot include an NSTR reason.")
    elif disposition == "2":
        if "245.10b" not in present:
            issues.append(f"{prefix} disposition 2 requires an NSTR reason.")
    elif disposition == "1":
        if "245.10b" in present:
            issues.append(f"{prefix} must not include an NSTR reason for a completed review.")
        finding = values.get("245.11")
        variance_count = sum(
            f"245.17.{number}" in present and f"245.18.{number}" in present
            for number in (1, 2, 3)
        )
        if finding == "2" and variance_count == 0:
            issues.append(f"{prefix} finding 2 requires at least one element/nature variance pair.")
        if values.get("245.12b") == "2" and finding != "2":
            issues.append(f"{prefix} an inaccurate recorded reason requires finding 2.")

        notice_required = values.get("245.13")
        if notice_required in {"1", "3"}:
            if "245.6" not in present:
                issues.append(f"{prefix} requires notice date field 245.6 when a notice was sent.")
            if values.get("245.14a") == "3" or values.get("245.14b") == "3":
                issues.append(
                    f"{prefix} cannot mark a notice as not sent when item 13 says it was sent."
                )
        elif notice_required in {"2", "4"}:
            if values.get("245.14a") != "3" or values.get("245.14b") != "3":
                issues.append(f"{prefix} items 14a and 14b must show that no notice was sent.")
            if values.get("245.14c") != "00" or values.get("245.14d") != "99":
                issues.append(f"{prefix} items 14c and 14d must use the no-notice codes.")
            if notice_required == "2" and finding != "2":
                issues.append(f"{prefix} a required notice that was not sent requires finding 2.")
        if notice_required in {"1", "3"} and (
            values.get("245.14c") == "00" or values.get("245.14d") == "99"
        ):
            issues.append(
                f"{prefix} notice reason and accuracy cannot use no-notice codes "
                "when a notice was sent."
            )
        if values.get("245.14a") == "2" or values.get("245.14b") == "2":
            if finding != "2":
                issues.append(f"{prefix} a deficient household notice requires finding 2.")
        if values.get("245.14d") in {"21", "22"} and finding != "2":
            issues.append(f"{prefix} an inaccurate notice reason requires finding 2.")

        action_timing = values.get("245.16a")
        if action_timing in {"2", "3"} and "245.16b" not in present:
            issues.append(
                f"{prefix} requires the action-day count when the action was early or late."
            )
        if action_timing == "1" and "245.16b" in present:
            issues.append(f"{prefix} must omit the action-day count when the action was timely.")
        notice_timing = values.get("245.16c")
        if notice_timing == "2" and "245.16d" not in present:
            issues.append(f"{prefix} requires the notice-day count when the notice was late.")
        if notice_timing in {"1", "3"} and "245.16d" in present:
            issues.append(
                f"{prefix} must omit the notice-day count when the notice was timely or not sent."
            )
    elif disposition is not None:
        issues.append(f"{prefix} disposition must be 1, 2, 3, or 4.")

    return issues


def _escape_field_value(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("\n", "\\\r\n")
    )


def build_snap_qcs_export(request: QCExportRequest) -> str:
    """Validates a transient review payload and returns USDA's variable-length text file."""
    if not _STATE_NAME.fullmatch(request.state_name):
        raise QCExportValidationError(
            [
                "State name must contain only letters, spaces, periods, commas, "
                "apostrophes, or hyphens."
            ]
        )

    fields_by_id = {field["id"]: field for field in _schema()["fields"]}
    allowed_forms = {"380", "380-1"} if request.case_type == "Active" else {"245"}
    issues: list[str] = []
    seen_reviews: set[str] = set()
    valid_records: list[list[tuple[QCExportField, dict[str, Any], str]]] = []

    for review_number, review in enumerate(request.reviews, start=1):
        if review.review_number in seen_reviews:
            issues.append(f"Review {review_number} repeats a review number in this file.")
        seen_reviews.add(review.review_number)

        seen_fields: set[tuple[str, int | None]] = set()
        narrative_lengths: dict[str, int] = {}
        mapped: list[tuple[QCExportField, dict[str, Any], str]] = []
        for field in review.fields:
            metadata = fields_by_id.get(field.field_id)
            if metadata is None or metadata["form"] not in allowed_forms:
                issues.append(
                    f"Review {review_number} contains a field not supported for "
                    f"{request.case_type} files."
                )
                continue
            if not field.value.strip():
                issues.append(
                    f"Review {review_number} has an empty value for field {field.field_id}."
                )
                continue
            if metadata["is_list"] != (field.row_index is not None):
                requirement = (
                    "a row number from 0 to 99"
                    if metadata["is_list"]
                    else "no row number"
                )
                issues.append(
                    f"Review {review_number} field {field.field_id} requires {requirement}."
                )
                continue
            key = (field.field_id, field.row_index)
            if key in seen_fields and not (
                field.row_index is None and _is_narrative_field(metadata)
            ):
                issues.append(f"Review {review_number} repeats field {field.field_id}.")
                continue
            seen_fields.add(key)
            normalized_value = (
                field.value.replace("\r\n", "\n")
                .replace("\r", "\n")
            )
            max_length = metadata["max_length"]
            if max_length is not None and len(normalized_value) > max_length:
                issues.append(
                    f"Review {review_number} field {field.field_id} exceeds its "
                    f"{max_length}-character limit."
                )
                continue
            if field.row_index is None and _is_narrative_field(metadata):
                narrative_lengths[field.field_id] = (
                    narrative_lengths.get(field.field_id, 0) + len(normalized_value)
                )
                if max_length is not None and narrative_lengths[field.field_id] > max_length:
                    issues.append(
                        f"Review {review_number} combined narrative field {field.field_id} "
                        f"exceeds its {max_length}-character limit."
                    )
                    continue
            if any(
                (ord(character) < 32 and character != "\n")
                or 127 <= ord(character) <= 159
                or unicodedata.category(character) == "Cs"
                for character in normalized_value
            ):
                issues.append(
                    f"Review {review_number} field {field.field_id} contains "
                    "unsupported control characters."
                )
                continue
            mapped.append((field, metadata, normalized_value))

        value_map = {
            field.field_id: value
            for field, _metadata, value in mapped
            if field.row_index is None
        }
        present = {
            field.field_id
            for field, _metadata, _value in mapped
            if field.row_index is None
        }
        for required in _required_fields(request.case_type, value_map):
            if required not in present:
                issues.append(f"Review {review_number} is missing required field {required}.")
        if request.case_type == "Negative":
            issues.extend(
                _validate_fns245_review(review_number, review, present, value_map)
            )
        valid_records.append(mapped)

    if issues:
        raise QCExportValidationError(issues)

    lines = [f"${request.case_type}"]
    for review, fields in zip(request.reviews, valid_records, strict=True):
        lines.append(review.review_number)
        for field, metadata, normalized_value in fields:
            field_id = field.field_id
            if metadata["is_list"]:
                field_id = f"{field_id}:{field.row_index}"
            lines.append("{" + field_id + "}" + _escape_field_value(normalized_value))

    embedded_line_breaks = sum(
        _escape_field_value(value).count("\r\n")
        for record in valid_records
        for _field, _metadata, value in record
    )
    row_count = len(lines) + 1 + embedded_line_breaks
    lines.append(
        f"$TRAIL${request.fiscal_year}${request.state_fips}${request.state_name}"
        f"${len(request.reviews)}${row_count}"
    )
    return "\r\n".join(lines) + "\r\n"


__all__ = [
    "MAX_EXPORT_REQUEST_BYTES",
    "QCExportField",
    "QCExportRequest",
    "QCExportReview",
    "QCExportValidationError",
    "build_snap_qcs_export",
    "snap_qcs_schema",
]
