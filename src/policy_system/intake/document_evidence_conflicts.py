"""Finds conflicting facts across documents a worker tied to the same household fact.

A worker ties each document to one intake, one member, one fact reference and one date
range (the evidence scope). When two documents in that scope give different values for
the same fact, both are flagged for staff review. No value is chosen automatically.

These models are GitHub main's ``document_verification`` evidence-comparison models,
moved here unchanged so the staff workspace can use them without the stored
document-verification rules.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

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
CandidateValue = StrictInt | StrictBool | StrictStr | None


class EvidenceScope(BaseModel):
    """Explicit association, never inferred from names or OCR."""

    model_config = ConfigDict(extra="forbid")

    intake_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    member_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    fact_reference: str = Field(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    fact_period_start: date
    fact_period_end: date

    @model_validator(mode="after")
    def ordered_period(self) -> EvidenceScope:
        if self.fact_period_end < self.fact_period_start:
            raise ValueError("The evidence period must end on or after its start date.")
        return self


class CandidateFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_fields: dict[str, CandidateValue] = Field(default_factory=dict, max_length=20)
    pay_frequency: Literal["weekly", "biweekly", "semimonthly", "monthly"] | None = None

    @field_validator("candidate_fields")
    @classmethod
    def validate_candidate_fields(
        cls, value: dict[str, CandidateValue],
    ) -> dict[str, CandidateValue]:
        for key, candidate in value.items():
            if not key or len(key) > 120:
                raise ValueError("Candidate field names must be 1 to 120 characters.")
            if isinstance(candidate, str) and (len(candidate) > 300 or not candidate.strip()):
                raise ValueError("Candidate text must contain 1 to 300 characters.")
            if key == "gross_pay_cents" and (
                type(candidate) is not int or candidate < 0
            ):
                raise ValueError("Gross pay must be nonnegative integer cents.")
            if key == "pay_frequency":
                raise ValueError("Use the separate pay_frequency field.")
        return value


class EvidenceCandidate(CandidateFacts):
    document_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    document_type: DocumentTypeValue
    evidence_scope: EvidenceScope


class ConflictSource(BaseModel):
    document_id: str
    document_type: str
    candidate_value: CandidateValue
    href: str


class DocumentFactConflict(BaseModel):
    status: Literal["CONFLICT_REQUIRES_STAFF_REVIEW"] = "CONFLICT_REQUIRES_STAFF_REVIEW"
    fact_key: str
    evidence_scope: EvidenceScope
    sources: list[ConflictSource]
    restricted_source_count: int = Field(default=0, ge=0)


class EvidenceComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    documents: list[EvidenceCandidate] = Field(min_length=1, max_length=25)

    @field_validator("documents")
    @classmethod
    def unique_documents(cls, value: list[EvidenceCandidate]) -> list[EvidenceCandidate]:
        if len({item.document_id for item in value}) != len(value):
            raise ValueError("Document references must be unique.")
        if len({item.evidence_scope.intake_id for item in value}) != 1:
            raise ValueError("Compare evidence within one intake at a time.")
        return value


class EvidenceComparison(BaseModel):
    status: Literal["NO_CONFLICT", "CONFLICT_REQUIRES_STAFF_REVIEW"]
    conflicts: list[DocumentFactConflict]
    human_review_required: bool = True
    retained: bool = False


def compare_document_candidates(
    documents: list[EvidenceCandidate], *, staff: bool = False,
) -> EvidenceComparison:
    """Compare each fact within one evidence scope across all document types, apart from policy rules."""
    grouped: dict[tuple[object, ...], list[tuple[EvidenceCandidate, CandidateValue]]] = {}
    for document in documents:
        scope = document.evidence_scope
        fields = dict(document.candidate_fields)
        if document.pay_frequency is not None:
            fields["pay_frequency"] = document.pay_frequency
        for fact_key, value in fields.items():
            if value is None:
                continue
            key = (
                scope.intake_id, scope.member_id, scope.fact_period_start,
                scope.fact_period_end, scope.fact_reference, fact_key,
            )
            grouped.setdefault(key, []).append((document, value))
    conflicts = []
    for group_key, entries in grouped.items():
        if len({(type(value).__name__, value) for _, value in entries}) < 2:
            continue
        conflicts.append(DocumentFactConflict(
            fact_key=str(group_key[-1]),
            evidence_scope=entries[0][0].evidence_scope,
            sources=[
                ConflictSource(
                    document_id=document.document_id, document_type=document.document_type,
                    candidate_value=value,
                    href=(
                        f"/staff#document-{document.document_id}" if staff
                        else f"#public-evidence-{document.document_id}"
                    ),
                )
                for document, value in entries
            ],
        ))
    return EvidenceComparison(
        status="CONFLICT_REQUIRES_STAFF_REVIEW" if conflicts else "NO_CONFLICT",
        conflicts=conflicts,
    )


class DocumentVerificationContext(BaseModel):
    """The transient scope used to check a document against stored rules."""

    model_config = ConfigDict(extra="forbid")

    program: str = Field(min_length=1, max_length=200)
    jurisdiction: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9-]+$")
    as_of_date: date
    verification_purpose: str = Field(min_length=1, max_length=100)
    case_stage: str = Field(min_length=1, max_length=60)


__all__ = [
    "CandidateFacts",
    "CandidateValue",
    "ConflictSource",
    "DocumentFactConflict",
    "DocumentTypeValue",
    "DocumentVerificationContext",
    "EvidenceCandidate",
    "EvidenceComparison",
    "EvidenceComparisonRequest",
    "EvidenceScope",
    "compare_document_candidates",
]
