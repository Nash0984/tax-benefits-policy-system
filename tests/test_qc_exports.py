from __future__ import annotations

from datetime import date

import pytest

from policy_system.evaluator import MultiProgramEvaluation, ProgramDetermination, WorksheetLine
from policy_system.qc import run_application_qc_checks
from policy_system.qc_exports import (
    QCExportRequest,
    QCExportValidationError,
    build_snap_qcs_export,
    snap_qcs_schema,
)


def active_review(*extra_fields: dict[str, object]) -> dict[str, object]:
    return {
        "review_number": "000123",
        "fields": [
            {"field_id": "380.A.CaseNumber", "value": "CASE000001"},
            {"field_id": "380.A.LAC", "value": "001"},
            {"field_id": "380.A.SampleMonth", "value": "202609"},
            {"field_id": "380.D.Disposition", "value": "1"},
            {"field_id": "380.D. Allotment", "value": "1000"},
            {"field_id": "380.D.Finding", "value": "1"},
            *extra_fields,
        ],
    }


def negative_review(disposition: str = "2") -> dict[str, object]:
    fields = [
        {"field_id": "245.2", "value": "CASE000001"},
        {"field_id": "245.3", "value": "001"},
        {"field_id": "245.4", "value": "202609"},
        {"field_id": "245.7", "value": "09/30/2026"},
        {"field_id": "245.8", "value": "1"},
        {"field_id": "245.9", "value": "1"},
        {"field_id": "245.10a", "value": disposition},
    ]
    if disposition == "2":
        fields.append({"field_id": "245.10b", "value": "01"})
    return {"review_number": "000123", "fields": fields}


def make_request(case_type: str, review: dict[str, object]) -> QCExportRequest:
    return QCExportRequest.model_validate(
        {
            "case_type": case_type,
            "fiscal_year": "2026",
            "state_fips": "42",
            "state_name": "Pennsylvania",
            "reviews": [review],
        }
    )


def test_current_usda_schema_keeps_owner_resolved_length_conflict() -> None:
    schema = snap_qcs_schema("Active")
    fields = {field["id"]: field for field in schema["fields"]}

    assert schema["database_version"] == "10.18"
    assert fields["380.365F.ExpType"]["source_max_lengths"] == [2, 100]
    assert fields["380.365F.ExpType"]["max_length"] == 100
    assert fields["380.365F.ExpType"]["validation_basis"] == "owner_selected_100_character_limit"


def test_active_export_uses_schema_fields_and_owner_selected_100_limit() -> None:
    export = build_snap_qcs_export(
        make_request(
            "Active",
            active_review({
                "field_id": "380.365F.ExpType",
                "value": "x" * 100,
                "row_index": 0,
            }),
        )
    )

    assert export.startswith("$Active\r\n000123\r\n")
    assert "{380.365F.ExpType:0}" + ("x" * 100) in export
    assert export.rstrip().splitlines()[-1] == "$TRAIL$2026$42$Pennsylvania$1$10"


def test_negative_export_escapes_text_and_counts_physical_rows() -> None:
    review = negative_review()
    review["fields"].append({
        "field_id": "245.C",
        "value": "A\\B{C}\nUnit 2",
    })
    export = build_snap_qcs_export(make_request("Negative", review))

    assert export.startswith("$Negative\r\n000123\r\n")
    assert "{245.C}A\\\\B\\{C\\}\\\r\nUnit 2" in export
    assert export.rstrip().splitlines()[-1] == "$TRAIL$2026$42$Pennsylvania$1$13"


def test_narrative_instances_can_repeat_and_join_in_order() -> None:
    export = build_snap_qcs_export(
        make_request(
            "Active",
            active_review(
                {"field_id": "380.D.Narrative", "value": "First part."},
                {"field_id": "380.D.Narrative", "value": "Second part."},
            ),
        )
    )

    assert export.count("{380.D.Narrative}") == 2
    assert export.index("First part.") < export.index("Second part.")


def test_fns245_checks_official_disposition_codes_and_prior_approval() -> None:
    nstr_review = negative_review()
    nstr_review["fields"][-1] = {"field_id": "245.10b", "value": "11"}
    with pytest.raises(QCExportValidationError) as missing_approval:
        build_snap_qcs_export(make_request("Negative", nstr_review))
    assert any("prior FNS approval" in issue for issue in missing_approval.value.issues)

    nstr_review["prior_fns_approval_confirmed"] = True
    build_snap_qcs_export(make_request("Negative", nstr_review))

    incomplete_review = negative_review("3")
    incomplete_review["prior_fns_approval_confirmed"] = True
    build_snap_qcs_export(make_request("Negative", incomplete_review))

    invalid_code = negative_review()
    invalid_code["fields"][6] = {"field_id": "245.10a", "value": "5"}
    with pytest.raises(QCExportValidationError) as invalid:
        build_snap_qcs_export(make_request("Negative", invalid_code))
    assert any("unsupported USDA code" in issue for issue in invalid.value.issues)


def test_fns245_completed_review_enforces_notice_and_finding_consistency() -> None:
    fields = [
        {"field_id": "245.2", "value": "CASE000001"},
        {"field_id": "245.3", "value": "001"},
        {"field_id": "245.4", "value": "202609"},
        {"field_id": "245.6", "value": "09/30/2026"},
        {"field_id": "245.7", "value": "09/30/2026"},
        {"field_id": "245.8", "value": "1"},
        {"field_id": "245.9", "value": "1"},
        {"field_id": "245.10a", "value": "1"},
        {"field_id": "245.11", "value": "1"},
        {"field_id": "245.12a", "value": "11"},
        {"field_id": "245.12b", "value": "1"},
        {"field_id": "245.13", "value": "1"},
        {"field_id": "245.14a", "value": "1"},
        {"field_id": "245.14b", "value": "1"},
        {"field_id": "245.14c", "value": "11"},
        {"field_id": "245.14d", "value": "11"},
        {"field_id": "245.15a", "value": "3"},
        {"field_id": "245.15b", "value": "3"},
        {"field_id": "245.15c", "value": "3"},
        {"field_id": "245.15d", "value": "3"},
        {"field_id": "245.16a", "value": "1"},
        {"field_id": "245.16c", "value": "1"},
        {"field_id": "245.19.1", "value": "01"},
        {"field_id": "245.20.1", "value": "01"},
        {"field_id": "245.V", "value": "The action and notice were reviewed."},
    ]
    review = {"review_number": "000123", "fields": fields}

    build_snap_qcs_export(make_request("Negative", review))

    fields[10] = {"field_id": "245.12b", "value": "2"}
    with pytest.raises(QCExportValidationError) as inconsistent:
        build_snap_qcs_export(make_request("Negative", review))
    assert any("inaccurate recorded reason requires finding 2"
               in issue for issue in inconsistent.value.issues)


def test_export_rejects_missing_required_fields_and_overlength_conflicting_field() -> None:
    with pytest.raises(QCExportValidationError) as missing:
        build_snap_qcs_export(make_request("Active", {
            "review_number": "000123",
            "fields": [{"field_id": "380.A.CaseNumber", "value": "CASE000001"}],
        }))
    assert any("missing required field" in issue for issue in missing.value.issues)

    with pytest.raises(QCExportValidationError) as overlength:
        build_snap_qcs_export(
            make_request(
                "Active",
                active_review({
                    "field_id": "380.365F.ExpType",
                    "value": "x" * 101,
                    "row_index": 0,
                }),
            )
        )
    assert any("100-character limit" in issue for issue in overlength.value.issues)


def test_export_rejects_fields_from_wrong_form_and_invalid_list_rows() -> None:
    with pytest.raises(QCExportValidationError) as wrong_form:
        build_snap_qcs_export(
            make_request(
                "Negative",
                {
                    "review_number": "000123",
                    "fields": [
                        *negative_review()["fields"],
                        {"field_id": "380.A.LAC", "value": "001"},
                    ],
                },
            )
        )
    assert any("not supported for Negative" in issue for issue in wrong_form.value.issues)

    with pytest.raises(ValueError):
        QCExportRequest.model_validate(
            {
                "case_type": "Active",
                "fiscal_year": "2026",
                "state_fips": "42",
                "state_name": "Pennsylvania",
                "reviews": [
                    active_review({
                        "field_id": "380.365F.ExpType",
                        "value": "Food",
                        "row_index": 100,
                    })
                ],
            }
        )


def _evaluation(results: list[ProgramDetermination]) -> MultiProgramEvaluation:
    return MultiProgramEvaluation.model_construct(
        jurisdiction="pa",
        jurisdiction_chain=["us", "pa"],
        as_of_date=date(2026, 10, 1),
        units=None,
        results=results,
    )


def test_application_qc_checks_every_result_and_marks_incomplete_outputs() -> None:
    programs = [
        "SNAP", "Medicaid", "CHIP", "LIHEAP", "EITC", "CTC", "ACTC",
        "State EITC", "VITA", "Property Tax/Rent Rebate",
        "Philadelphia Homestead", "Philadelphia LOOP", "Philadelphia Wage Tax",
        "Cross Program",
    ]
    results = [
        ProgramDetermination(
            program=name,
            status="MISSING_FACTS",
            reason="Facts remain.",
            missing_fields=["monthly_income"],
        )
        for name in programs
    ]
    report = run_application_qc_checks(
        _evaluation(results),
        {name: [object()] for name in programs},
    )

    assert report.program_count == 14
    assert report.incomplete_count == 14
    assert report.overall_status == "INCOMPLETE"
    assert all(result.status == "INCOMPLETE" for result in report.results)
    assert "do not independently verify policy interpretation" in report.scope_note


def test_application_qc_flags_completed_result_without_active_authority() -> None:
    result = ProgramDetermination(
        program="SNAP",
        status="ELIGIBLE",
        monthly_amount_cents=100,
        reason="Eligible",
        citations=["7 CFR § 273.10"],
        worksheet=[
            WorksheetLine(
                step="gross_income",
                label="Gross income",
                amount_cents=1000,
                citation="7 CFR § 273.10",
            )
        ],
    )

    report = run_application_qc_checks(_evaluation([result]), {})

    assert report.overall_status == "NEEDS_REVIEW"
    assert report.results[0].status == "REVIEW"
    assert any(check.code == "official_source_trace" and check.status == "REVIEW"
               for check in report.results[0].checks)
