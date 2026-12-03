"""Source-linked, deterministic checks for document evidence candidates."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from policy_system.repository import (
    DocumentVerificationRuleRecord,
    PolicyRepositoryProtocol,
    compute_sha256_hex,
)

VerificationStatus = Literal[
    "CANDIDATE_FOUND_REQUIRES_REVIEW",
    "NO_CANDIDATE_FOUND",
    "NO_VERIFIED_AUTHORITY",
]
FindingStatus = Literal[
    "CANDIDATE_FOUND_REQUIRES_REVIEW",
    "NO_CANDIDATE_FOUND",
    "UNCERTAIN_EXTRACTION",
]
DocumentTypeValue = Literal[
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
    "unknown",
]
ExtractionStatus = Literal["TEXT_FOUND", "LIMITED_TEXT", "NO_TEXT"]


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


def is_integrity_checked_document_rule(rule: DocumentVerificationRuleRecord) -> bool:
    return (
        rule.quote_sha256 == compute_sha256_hex(rule.source_quote)
        and _has_safe_source_url(rule.source_url)
    )


class DocumentRequirementFinding(BaseModel):
    """One effective-dated requirement checked against this scan."""

    rule_id: str
    rule_key: str
    status: FindingStatus
    candidate_fields: list[str] = Field(default_factory=list)
    source_scope_note: str | None = None
    citation: str
    source_quote: str
    source_url: str
    effective_from: date
    effective_to: date | None = None
    human_review_required: bool = True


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
    extraction_quality_status: ExtractionStatus | None = None
    requirements: list[DocumentRequirementFinding] = Field(default_factory=list)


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


class DocumentVerificationContext(BaseModel):
    """The transient scope used to check a document against stored rules."""

    model_config = ConfigDict(extra="forbid")

    program: str = Field(min_length=1, max_length=200)
    jurisdiction: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
    as_of_date: date
    verification_purpose: str = Field(min_length=1, max_length=100)
    case_stage: str = Field(min_length=1, max_length=60)


class DocumentEvidenceRecheckRequest(DocumentVerificationContext):
    """Rechecks corrected, non-identifying candidate facts without document content."""

    document_type: DocumentTypeValue
    candidate_fields: dict[str, int | bool | None] = Field(
        default_factory=dict, max_length=20
    )
    pay_frequency: Literal["weekly", "biweekly", "semimonthly", "monthly"] | None = None

    @field_validator("candidate_fields")
    @classmethod
    def validate_candidate_fields(
        cls, value: dict[str, int | bool | None]
    ) -> dict[str, int | bool | None]:
        for key, candidate in value.items():
            if not key or len(key) > 120:
                raise ValueError("Candidate field names must be 1 to 120 characters.")
            if key == "gross_pay_cents" and (
                not isinstance(candidate, int) or isinstance(candidate, bool) or candidate < 0
            ):
                raise ValueError("Gross pay must be nonnegative integer cents.")
        return value


def assess_document_context(
    repo: PolicyRepositoryProtocol,
    context: DocumentVerificationContext,
    document_type: str,
    candidate_fields: Mapping[str, object],
    extraction_quality_status: ExtractionStatus | None = None,
    document_types: list[str] | None = None,
) -> DocumentEvidenceAssessment:
    """Load active rules for one context and assess every integrity-checked rule."""
    rules = [
        rule
        for rule in repo.list_document_verification_rules(
            program=context.program,
            jurisdiction=context.jurisdiction,
            as_of=context.as_of_date,
            verification_purpose=context.verification_purpose,
            case_stage=context.case_stage,
        )
        if is_integrity_checked_document_rule(rule)
    ]
    return assess_document_evidence(
        program=context.program,
        jurisdiction=context.jurisdiction,
        as_of_date=context.as_of_date,
        verification_purpose=context.verification_purpose,
        case_stage=context.case_stage,
        document_type=document_type,
        candidate_fields=candidate_fields,
        rules=rules,
        extraction_quality_status=extraction_quality_status,
        document_types=document_types,
    )


class DocumentVerificationRuleQuery(BaseModel):
    """Safe, non-household query for the source-linked verification rules."""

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
    candidate_fields: Mapping[str, object],
    rules: list[DocumentVerificationRuleRecord],
    extraction_quality_status: ExtractionStatus | None = None,
    document_types: list[str] | None = None,
) -> DocumentEvidenceAssessment:
    """Check every active, integrity-checked rule against scan candidates.

    A missing scan candidate is not treated as an unmet legal requirement. This
    function never declares a document legally sufficient; every finding requires
    human review and includes its governing source.
    """
    active_rules = [
        item
        for item in rules
        if item.program == program
        and item.verification_purpose == verification_purpose
        and item.case_stage in {case_stage, "any"}
        and item.effective_from <= as_of_date
        and (item.effective_to is None or as_of_date < item.effective_to)
        and is_integrity_checked_document_rule(item)
    ]
    if not active_rules:
        return DocumentEvidenceAssessment(
            program=program,
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            verification_purpose=verification_purpose,
            case_stage=case_stage,
            status="NO_VERIFIED_AUTHORITY",
            summary=(
                "No active, integrity-checked, source-linked rule covers this program, "
                "jurisdiction, date, and verification stage. Do not treat this scan as proof."
            ),
            candidate_fields=[],
            extraction_quality_status=extraction_quality_status,
        )

    rule_candidates = [_candidate_definition(rule) for rule in active_rules]
    if any(item is None for item in rule_candidates):
        return DocumentEvidenceAssessment(
            program=program,
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            verification_purpose=verification_purpose,
            case_stage=case_stage,
            status="NO_VERIFIED_AUTHORITY",
            summary=(
                "At least one stored rule definition is incomplete. No partial assessment "
                "was returned; a policy editor must resolve the rule data."
            ),
            candidate_fields=[],
            extraction_quality_status=extraction_quality_status,
        )

    findings: list[DocumentRequirementFinding] = []
    matched_rule_summaries: list[str] = []
    any_candidate = False
    observed_types = set(document_types or []) | {document_type}
    for rule, supported in zip(active_rules, rule_candidates, strict=True):
        assert supported is not None
        definition = rule.rule_definition
        supported_types, supported_fields = supported
        found = [
            field
            for field in supported_fields
            if field in candidate_fields and _candidate_value_present(candidate_fields[field])
        ]
        type_matches = "*" in supported_types or bool(
            observed_types.intersection(supported_types)
        )
        has_candidate = type_matches and (
            not supported_fields or bool(found)
        )
        any_candidate = any_candidate or has_candidate
        if extraction_quality_status in {"LIMITED_TEXT", "NO_TEXT"}:
            finding_status: FindingStatus = "UNCERTAIN_EXTRACTION"
        elif has_candidate:
            finding_status = "CANDIDATE_FOUND_REQUIRES_REVIEW"
        else:
            finding_status = "NO_CANDIDATE_FOUND"
        finding = DocumentRequirementFinding(
            rule_id=rule.rule_id,
            rule_key=rule.rule_key,
            status=finding_status,
            candidate_fields=found,
            source_scope_note=_source_scope_for_rule(rule),
            citation=rule.citation,
            source_quote=rule.source_quote,
            source_url=rule.source_url,
            effective_from=rule.effective_from,
            effective_to=rule.effective_to,
        )
        findings.append(finding)
        summary_key = "review_summary" if has_candidate else "no_match_summary"
        summary = definition.get(summary_key)
        if isinstance(summary, str) and summary.strip():
            matched_rule_summaries.append(summary.strip())

    if not findings:
        return DocumentEvidenceAssessment(
            program=program,
            jurisdiction=jurisdiction,
            as_of_date=as_of_date,
            verification_purpose=verification_purpose,
            case_stage=case_stage,
            status="NO_VERIFIED_AUTHORITY",
            summary="The stored rule definition is incomplete and requires policy-editor review.",
            candidate_fields=[],
            extraction_quality_status=extraction_quality_status,
        )

    first_rule = active_rules[0]
    first_summary = matched_rule_summaries[0] if matched_rule_summaries else ""
    scope_notes = list(dict.fromkeys(
        finding.source_scope_note
        for finding in findings
        if finding.source_scope_note
    ))
    if not scope_notes and any(rule.jurisdiction_code == "us" for rule in active_rules):
        scope_notes.append(
            "Federal baseline only; state and local document procedures are not encoded."
        )
    source_scope_note = " ".join(scope_notes) or None
    if extraction_quality_status in {"LIMITED_TEXT", "NO_TEXT"}:
        summary = (
            "Text extraction is uncertain. Review the original document and each checked "
            "requirement; no requirement is treated as met or unmet."
        )
    elif any_candidate:
        summary = first_summary or (
            "A candidate was found for at least one checked requirement. Compare it with "
            "the original and each cited source."
        )
    else:
        summary = first_summary or (
            "No supported candidate was found in this scan. This does not establish that "
            "a requirement is unmet; other evidence may apply."
        )

    return DocumentEvidenceAssessment(
        program=program,
        jurisdiction=jurisdiction,
        as_of_date=as_of_date,
        verification_purpose=verification_purpose,
        case_stage=case_stage,
        status="CANDIDATE_FOUND_REQUIRES_REVIEW" if any_candidate else "NO_CANDIDATE_FOUND",
        summary=summary,
        candidate_fields=sorted(
            {field for finding in findings for field in finding.candidate_fields}
        ),
        source_scope_note=(
            source_scope_note if isinstance(source_scope_note, str) else None
        ),
        citation=first_rule.citation,
        source_quote=first_rule.source_quote,
        source_url=first_rule.source_url,
        effective_from=first_rule.effective_from,
        effective_to=first_rule.effective_to,
        human_review_required=True,
        extraction_quality_status=extraction_quality_status,
        requirements=findings,
    )


def _candidate_definition(
    rule: DocumentVerificationRuleRecord,
) -> tuple[list[str], list[str]] | None:
    document_types = rule.rule_definition.get("candidate_document_types")
    candidate_fields = rule.rule_definition.get("candidate_fields")
    if (
        not isinstance(document_types, list)
        or not all(isinstance(item, str) for item in document_types)
        or not isinstance(candidate_fields, list)
        or not all(isinstance(item, str) for item in candidate_fields)
    ):
        return None
    return document_types, candidate_fields


def _candidate_value_present(value: object) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _source_scope_for_rule(rule: DocumentVerificationRuleRecord) -> str | None:
    for key in ("source_scope", "source_boundary"):
        note = rule.rule_definition.get(key)
        if isinstance(note, str):
            return note
    return None
