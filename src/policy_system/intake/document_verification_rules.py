"""Source-linked, deterministic checks of document evidence candidates.

Each check compares facts read from a document (or typed by a person) with the stored,
effective-dated verification rules for one program, jurisdiction, purpose and case stage. A
check never decides that a document is sufficient: every finding needs human review and
carries its governing citation, source quote and source link. The 4.4.0 sufficiency prover in
`policy_system.verification.prover_sufficiency` answers a different question (whether a
pre-classified document proves a fact category); this module answers which written rule
applies and whether the scan found a candidate for it.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Literal
from urllib.parse import urlsplit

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

from policy_system.persistence.repository_document_rules import (
    DocumentRuleRepositoryProtocol,
    DocumentVerificationRuleRecord,
)
from policy_system.persistence.repository_models import compute_sha256_hex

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
CaseFactAssessmentStatus = Literal[
    "VERIFICATION_TRIGGERED",
    "NO_TRIGGER_FROM_THIS_RULE",
    "NOT_APPLICABLE",
    "UNDETERMINED",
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
    """Compare each fact for the same person, job and period across all document types.

    The comparison does not depend on whether a policy accepts the document.
    """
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


class CaseFactAssessment(BaseModel):
    """A source-linked recertification condition checked against transient facts."""

    rule_id: str
    rule_key: str
    status: CaseFactAssessmentStatus
    summary: str
    unresolved_facts: list[str] = Field(default_factory=list)
    threshold_cents: int | None = None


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
    case_fact_assessments: list[CaseFactAssessment] = Field(default_factory=list)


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


class SnapRecertificationCaseFacts(BaseModel):
    """Non-identifying facts supplied for this request and never persisted."""

    model_config = ConfigDict(extra="forbid")

    income_source_changed: bool | None = Field(default=None, strict=True)
    prior_income_cents: int | None = Field(default=None, strict=True, ge=0)
    current_income_cents: int | None = Field(default=None, strict=True, ge=0)
    actual_utility_expense_applies: bool | None = Field(default=None, strict=True)
    prior_utility_expense_cents: int | None = Field(default=None, strict=True, ge=0)
    current_utility_expense_cents: int | None = Field(default=None, strict=True, ge=0)
    medical_expenses_previously_reported: bool | None = Field(default=None, strict=True)
    prior_medical_expense_cents: int | None = Field(default=None, strict=True, ge=0)
    current_medical_expense_cents: int | None = Field(default=None, strict=True, ge=0)
    information_incomplete: bool | None = Field(default=None, strict=True)
    information_inaccurate: bool | None = Field(default=None, strict=True)
    information_inconsistent: bool | None = Field(default=None, strict=True)
    information_outdated: bool | None = Field(default=None, strict=True)


class DocumentEvidenceRecheckRequest(DocumentVerificationContext, CandidateFacts):
    """Rechecks corrected, non-identifying candidate facts without document content."""

    document_type: DocumentTypeValue
    case_facts: SnapRecertificationCaseFacts | None = None


class StaffDocumentRecheckRequest(DocumentEvidenceRecheckRequest):
    evidence_scope: EvidenceScope | None = None


def assess_document_context(
    repo: DocumentRuleRepositoryProtocol,
    context: DocumentVerificationContext,
    document_type: str,
    candidate_fields: Mapping[str, object],
    extraction_quality_status: ExtractionStatus | None = None,
    document_types: list[str] | None = None,
    case_facts: SnapRecertificationCaseFacts | None = None,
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
        case_facts=case_facts,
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
    case_facts: SnapRecertificationCaseFacts | None = None,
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
        case_fact_assessments=(
            _assess_snap_recertification_facts(active_rules, case_facts)
            if program == "SNAP" and case_stage == "recertification"
            else []
        ),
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


def _assess_snap_recertification_facts(
    rules: list[DocumentVerificationRuleRecord],
    facts: SnapRecertificationCaseFacts | None,
) -> list[CaseFactAssessment]:
    assessments: list[CaseFactAssessment] = []
    for rule in rules:
        if rule.program != "SNAP" or rule.case_stage != "recertification":
            continue
        if rule.verification_purpose not in {
            "gross_nonexempt_income",
            "medical_expense",
            "utility_expense",
        }:
            continue
        threshold_key = (
            "income_change_threshold_cents"
            if rule.verification_purpose == "gross_nonexempt_income"
            else "expense_change_threshold_cents"
        )
        parameters = rule.rule_definition.get("policy_parameters")
        threshold = parameters.get(threshold_key) if isinstance(parameters, dict) else None
        if type(threshold) is not int or threshold < 0:
            assessments.append(
                CaseFactAssessment(
                    rule_id=rule.rule_id,
                    rule_key=rule.rule_key,
                    status="UNDETERMINED",
                    summary=(
                        "The stored rule does not contain a usable threshold; "
                        "policy review is required."
                    ),
                    unresolved_facts=[f"policy_parameters.{threshold_key}"],
                )
            )
            continue
        assessments.append(
            _assess_snap_recertification_rule(rule, threshold, facts)
        )
    return assessments


def _assess_snap_recertification_rule(
    rule: DocumentVerificationRuleRecord,
    threshold_cents: int,
    facts: SnapRecertificationCaseFacts | None,
) -> CaseFactAssessment:
    purpose = rule.verification_purpose
    if facts is None:
        unresolved = _required_case_facts(purpose)
        return CaseFactAssessment(
            rule_id=rule.rule_id,
            rule_key=rule.rule_key,
            status="UNDETERMINED",
            summary=(
                "The recertification condition cannot be assessed because no case facts "
                "were supplied. No missing facts were assumed."
            ),
            unresolved_facts=unresolved,
            threshold_cents=threshold_cents,
        )

    if purpose == "utility_expense" and facts.actual_utility_expense_applies is False:
        return CaseFactAssessment(
            rule_id=rule.rule_id,
            rule_key=rule.rule_key,
            status="NOT_APPLICABLE",
            summary=(
                "The case uses a standard utility allowance, so this actual-utility-expense "
                "condition does not apply."
            ),
            threshold_cents=threshold_cents,
        )

    information_flags = {
        "information_incomplete": facts.information_incomplete,
        "information_inaccurate": facts.information_inaccurate,
        "information_inconsistent": facts.information_inconsistent,
        "information_outdated": facts.information_outdated,
    }
    information_needs_verification = any(value is True for value in information_flags.values())
    unresolved_information = [
        name for name, value in information_flags.items() if value is None
    ]

    if purpose == "gross_nonexempt_income":
        if facts.income_source_changed is True:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "The income source changed; the stored recertification rule calls for "
                "verification.",
            )
        difference = _known_difference(facts.prior_income_cents, facts.current_income_cents)
        if difference is not None and difference > threshold_cents:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "The reported income change exceeds the threshold in the stored "
                "recertification rule.",
            )
        unresolved = []
        if facts.income_source_changed is None:
            unresolved.append("income_source_changed")
        unresolved.extend(_missing_amounts(
            facts.prior_income_cents, "prior_income_cents",
            facts.current_income_cents, "current_income_cents",
        ))
        if information_needs_verification:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "At least one information-quality condition was marked yes; the affected "
                "information requires review.",
            )
        if unresolved_information:
            unresolved.extend(unresolved_information)
        if unresolved:
            return _undetermined_case_fact_assessment(rule, threshold_cents, unresolved)
        return _no_trigger_case_fact_assessment(rule, threshold_cents)

    if purpose == "medical_expense":
        if facts.medical_expenses_previously_reported is False:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "The medical expenses were not previously reported; the stored "
                "recertification rule calls for verification.",
            )
        difference = _known_difference(
            facts.prior_medical_expense_cents, facts.current_medical_expense_cents
        )
        if difference is not None and difference > threshold_cents:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "The recurring medical-expense change exceeds the threshold in the stored "
                "recertification rule.",
            )
        unresolved = _missing_amounts(
            facts.prior_medical_expense_cents, "prior_medical_expense_cents",
            facts.current_medical_expense_cents, "current_medical_expense_cents",
        )
        if facts.medical_expenses_previously_reported is None:
            unresolved.append("medical_expenses_previously_reported")
        if information_needs_verification:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "At least one information-quality condition was marked yes; the affected "
                "information requires review.",
            )
        unresolved.extend(unresolved_information)
        if unresolved:
            return _undetermined_case_fact_assessment(rule, threshold_cents, unresolved)
        return _no_trigger_case_fact_assessment(rule, threshold_cents)

    if purpose == "utility_expense":
        if facts.actual_utility_expense_applies is None:
            return _undetermined_case_fact_assessment(
                rule, threshold_cents,
                ["actual_utility_expense_applies"],
            )
        difference = _known_difference(
            facts.prior_utility_expense_cents, facts.current_utility_expense_cents
        )
        if difference is not None and difference > threshold_cents:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "The actual utility-expense change exceeds the threshold in the stored "
                "recertification rule.",
            )
        unresolved = _missing_amounts(
            facts.prior_utility_expense_cents, "prior_utility_expense_cents",
            facts.current_utility_expense_cents, "current_utility_expense_cents",
        )
        if information_needs_verification:
            return _triggered_case_fact_assessment(
                rule, threshold_cents,
                "At least one information-quality condition was marked yes; the affected "
                "information requires review.",
            )
        unresolved.extend(unresolved_information)
        if unresolved:
            return _undetermined_case_fact_assessment(rule, threshold_cents, unresolved)
        return _no_trigger_case_fact_assessment(rule, threshold_cents)

    raise ValueError(f"Unsupported SNAP recertification purpose: {purpose}")


def _required_case_facts(purpose: str) -> list[str]:
    common = [
        "information_incomplete",
        "information_inaccurate",
        "information_inconsistent",
        "information_outdated",
    ]
    if purpose == "gross_nonexempt_income":
        return [
            "income_source_changed",
            "prior_income_cents",
            "current_income_cents",
            *common,
        ]
    if purpose == "medical_expense":
        return [
            "medical_expenses_previously_reported",
            "prior_medical_expense_cents",
            "current_medical_expense_cents",
            *common,
        ]
    if purpose == "utility_expense":
        return [
            "actual_utility_expense_applies",
            "prior_utility_expense_cents",
            "current_utility_expense_cents",
            *common,
        ]
    return []


def _known_difference(prior: int | None, current: int | None) -> int | None:
    if prior is None or current is None:
        return None
    return abs(current - prior)


def _missing_amounts(
    prior: int | None,
    prior_name: str,
    current: int | None,
    current_name: str,
) -> list[str]:
    missing = []
    if prior is None:
        missing.append(prior_name)
    if current is None:
        missing.append(current_name)
    return missing


def _triggered_case_fact_assessment(
    rule: DocumentVerificationRuleRecord,
    threshold_cents: int,
    summary: str,
) -> CaseFactAssessment:
    return CaseFactAssessment(
        rule_id=rule.rule_id,
        rule_key=rule.rule_key,
        status="VERIFICATION_TRIGGERED",
        summary=summary,
        threshold_cents=threshold_cents,
    )


def _no_trigger_case_fact_assessment(
    rule: DocumentVerificationRuleRecord,
    threshold_cents: int,
) -> CaseFactAssessment:
    return CaseFactAssessment(
        rule_id=rule.rule_id,
        rule_key=rule.rule_key,
        status="NO_TRIGGER_FROM_THIS_RULE",
        summary=(
            "The supplied facts do not trigger this recertification rule. "
            "Other verification requirements may still apply, and this does not mean "
            "a document is accepted."
        ),
        threshold_cents=threshold_cents,
    )


def _undetermined_case_fact_assessment(
    rule: DocumentVerificationRuleRecord,
    threshold_cents: int,
    unresolved_facts: list[str],
) -> CaseFactAssessment:
    return CaseFactAssessment(
        rule_id=rule.rule_id,
        rule_key=rule.rule_key,
        status="UNDETERMINED",
        summary=(
            "The recertification condition cannot be determined from the supplied facts. "
            "No missing facts were assumed."
        ),
        unresolved_facts=list(dict.fromkeys(unresolved_facts)),
        threshold_cents=threshold_cents,
    )


def _source_scope_for_rule(rule: DocumentVerificationRuleRecord) -> str | None:
    for key in ("source_scope", "source_boundary"):
        note = rule.rule_definition.get(key)
        if isinstance(note, str):
            return note
    return None
