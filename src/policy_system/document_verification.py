"""Source-linked, deterministic checks for document evidence candidates."""

from __future__ import annotations

from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from policy_system.repository import DocumentVerificationRuleRecord, compute_sha256_hex

VerificationStatus = Literal[
    "CANDIDATE_FOUND_REQUIRES_REVIEW",
    "NO_CANDIDATE_FOUND",
    "NO_VERIFIED_AUTHORITY",
]


def _has_safe_source_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def is_verified_document_rule(rule: DocumentVerificationRuleRecord) -> bool:
    return (
        rule.quote_sha256 == compute_sha256_hex(rule.source_quote)
        and _has_safe_source_url(rule.source_url)
    )


class DocumentEvidenceAssessment(BaseModel):
    program: str
    jurisdiction: str
    as_of_date: date
    verification_purpose: str
    case_stage: str
    status: VerificationStatus
    summary: str
    candidate_fields: list[str]
    source_scope_note: str | None = None
    citation: str | None = None
    source_quote: str | None = None
    source_url: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    human_review_required: bool = True


class DocumentEvidenceRequest(BaseModel):
    """MCP accepts reviewed, non-identifying candidates only; never document content."""

    model_config = ConfigDict(extra="forbid")

    program: str = Field(min_length=1, max_length=200)
    jurisdiction: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
    as_of_date: date
    verification_purpose: str = Field(min_length=1, max_length=100)
    case_stage: str = Field(min_length=1, max_length=60)
    document_type: Literal[
        "paystub",
        "award_notice",
        "utility_bill",
        "property_tax_record",
        "rent_certificate",
        "lease_or_rent_receipt",
        "medical_expense",
        "relationship_document",
        "age_record",
        "identity_document",
        "citizenship_immigration_document",
        "disability_record",
        "business_income_record",
        "death_certificate",
        "employer_work_location_record",
        "community_engagement_record",
        "school_enrollment_record",
        "tax_document",
    ]
    gross_pay_cents: int | None = Field(default=None, ge=0)


class DocumentVerificationRuleQuery(BaseModel):
    """Safe, non-household query for the source-backed verification rules."""

    model_config = ConfigDict(extra="forbid")

    program: str = Field(min_length=1, max_length=200)
    jurisdiction: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
    as_of_date: date
    verification_purpose: str = Field(min_length=1, max_length=100)
    case_stage: str = Field(min_length=1, max_length=60)


def assess_document_evidence(
    *,
    program: str,
    jurisdiction: str,
    as_of_date: date,
    verification_purpose: str,
    case_stage: str,
    document_type: str,
    document_types: list[str] | None = None,
    candidate_fields: dict[str, object],
    rules: list[DocumentVerificationRuleRecord],
) -> DocumentEvidenceAssessment:
    """Find whether OCR produced a fact relevant to an active, source-backed rule.

    This function never declares a document legally sufficient. It only reports a
    candidate fact and keeps the governing source visible for human review.
    """
    rule = next(
        (
            item for item in rules
            if item.program == program
            and item.verification_purpose == verification_purpose
            and item.case_stage in {case_stage, "any"}
        ),
        None,
    )
    if rule is None or not is_verified_document_rule(rule):
        return DocumentEvidenceAssessment(
            program=program,
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            verification_purpose=verification_purpose,
            case_stage=case_stage,
            status="NO_VERIFIED_AUTHORITY",
            summary=(
                "No active, source-verified rule covers this program, jurisdiction, "
                "date, and verification stage. Do not treat this scan as proof."
            ),
            candidate_fields=[],
        )

    definition = rule.rule_definition
    supported_types = definition.get("candidate_document_types", [])
    supported_fields = definition.get("candidate_fields", [])
    if not isinstance(supported_types, list) or not isinstance(supported_fields, list):
        return DocumentEvidenceAssessment(
            program=program,
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            verification_purpose=verification_purpose,
            case_stage=case_stage,
            status="NO_VERIFIED_AUTHORITY",
            summary="The stored rule definition is incomplete and requires policy-editor review.",
            candidate_fields=[],
        )

    found = [
        field
        for field in supported_fields
        if isinstance(field, str)
        and field in candidate_fields
        and candidate_fields[field] is not None
    ]
    observed_types = set(document_types or []) | {document_type}
    supported_type_set = {
        item for item in supported_types if isinstance(item, str)
    }
    type_matches = "*" in supported_type_set or bool(
        observed_types.intersection(supported_type_set)
    )
    has_candidate = type_matches and (not supported_fields or bool(found))
    summary = (
        str(definition.get("review_summary", ""))
        if has_candidate
        else str(definition.get("no_match_summary", ""))
    )
    source_scope_note = definition.get("source_scope")
    if not isinstance(source_scope_note, str) and rule.jurisdiction_code == "us":
        source_scope_note = (
            "Federal baseline only; state and local document procedures are not encoded."
        )
    if not summary:
        summary = (
            "A candidate fact was extracted. Compare it with the original and the source rule."
            if has_candidate
            else "This scan did not find a supported fact for the selected requirement."
        )

    return DocumentEvidenceAssessment(
        program=program,
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        verification_purpose=verification_purpose,
        case_stage=case_stage,
        status="CANDIDATE_FOUND_REQUIRES_REVIEW" if has_candidate else "NO_CANDIDATE_FOUND",
        summary=summary,
        candidate_fields=found,
        source_scope_note=(
            source_scope_note if isinstance(source_scope_note, str) else None
        ),
        citation=rule.citation,
        source_quote=rule.source_quote,
        source_url=rule.source_url,
        effective_from=rule.effective_from,
        effective_to=rule.effective_to,
        human_review_required=True,
    )
