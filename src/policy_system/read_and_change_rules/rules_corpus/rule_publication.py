"""Owner-approved, source-checked publication of corpus rules into the shared evaluator."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from policy_system.read_and_change_rules.policy_sources.source_evidence import (
    ApprovedSourceRetriever,
    SourceEvidenceError,
    SourceTextRetriever,
    load_approved_source_hosts,
    source_contains_exact_excerpt,
)
from policy_system.read_and_change_rules.published_rules_repository import (
    PublishedRulesRepositoryProtocol,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_checks import (
    CASE_FACT_UNITS,
    UnsupportedRuleExpression,
    rule_set_conflict,
    validate_rule_expression,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_contracts import (
    PublishedRuleAuthorityEvidence,
    PublishedRuleBinding,
    PublishedRuleRecord,
)
from policy_system.read_and_change_rules.rules_corpus.source_rule_corpus import (
    get_rules_corpus_item,
)
from policy_system.stored_records.repository_models import PolicyRepositoryProtocol
from policy_system.work_a_case.staff_principal import StaffPrincipal, can_publish_policy

RuleCollection = Literal["registered", "alternate_rules", "legacy_axioms", "formal_adapter"]


class RulePublicationConflict(ValueError):
    """A stored revision differs from the revision the Owner reviewed."""


class AuthorityExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(min_length=1, max_length=2048)
    quote: str = Field(min_length=1, max_length=50_000)


class RuleActivationRequest(BaseModel):
    """The client proposes content, never its approver, timestamps or version."""

    model_config = ConfigDict(extra="forbid")

    collection: RuleCollection
    source_item_id: str = Field(min_length=1, max_length=512)
    expected_source_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    expected_previous_revision_id: str | None = Field(
        default=None, min_length=1, max_length=120,
    )
    effective_from: date
    effective_to: date | None = None
    calculation_program: str | None = Field(default=None, min_length=1, max_length=200)
    executable_expression: str = Field(min_length=1, max_length=32_000)
    transformation_explanation: str = Field(min_length=1, max_length=20_000)
    bindings: list[PublishedRuleBinding] = Field(max_length=128)
    authorities: list[AuthorityExcerpt] = Field(min_length=1, max_length=10)


class RuleActivationReport(BaseModel):
    valid: bool
    issues: list[str]
    source_item_id: str
    source_record_digest: str
    program_code: str | None = None
    jurisdiction_code: str | None = None
    published_revision: PublishedRuleRecord | None = None


class PublishedRuleStoreProtocol(Protocol):
    def import_corpus(self) -> dict[str, Any]: ...

    def status(self) -> dict[str, Any]: ...

    def check(
        self,
        proposal: PublishedRuleRecord,
        expected_previous_revision_id: str | None,
        repo: PolicyRepositoryProtocol,
    ) -> None: ...

    def publish(
        self,
        proposal: PublishedRuleRecord,
        expected_previous_revision_id: str | None,
        repo: PolicyRepositoryProtocol,
    ) -> PublishedRuleRecord: ...


def _digest(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def validate_activation_parameters(
    rule: PublishedRuleRecord,
    repo: PolicyRepositoryProtocol,
    recorded_at: datetime,
) -> None:
    """Check bindings over the whole effective interval, not just today's date."""
    validate_rule_expression(rule)
    parameter_bindings = [binding for binding in rule.bindings if binding.source == "parameter"]
    for binding in rule.bindings:
        if binding.source == "case_fact" and CASE_FACT_UNITS.get(
            str(binding.fact_key),
        ) != binding.unit:
            raise ValueError(f"No case fact with the declared unit exists: {binding.fact_key}.")
    if not parameter_bindings:
        return
    specs = [
        (str(binding.parameter_key), str(binding.parameter_dimension))
        for binding in parameter_bindings
    ]
    dates = {rule.effective_from}
    for parameter in repo.list_all_parameter_records():
        if (parameter.param_key, parameter.dimension) not in specs:
            continue
        for boundary in (parameter.effective_from, parameter.effective_to):
            if boundary is not None and boundary >= rule.effective_from and (
                rule.effective_to is None or boundary < rule.effective_to
            ):
                dates.add(boundary)
    for policy_date in sorted(dates):
        parameters = repo.resolve_parameters(
            rule.jurisdiction_code, policy_date, specs, as_of_recorded=recorded_at,
        )
        for binding, spec in zip(parameter_bindings, specs, strict=True):
            resolved = parameters.get(spec)
            if resolved is None:
                raise ValueError(f"Missing parameter {spec} on {policy_date}.")
            if resolved.unit != binding.unit:
                raise ValueError(f"Parameter {spec} has a different unit on {policy_date}.")
            if binding.sort not in {"Int", "Bool"} or (
                binding.sort == "Bool"
                and (resolved.unit != "boolean_int" or resolved.value_int not in (0, 1))
            ):
                raise ValueError(f"Parameter {spec} does not match its declared scalar type.")


def validate_activation_conflicts(
    proposal: PublishedRuleRecord,
    existing: list[PublishedRuleRecord],
    repo: PolicyRepositoryProtocol,
) -> None:
    """Validate each overlapping policy period and inherited jurisdiction."""
    jurisdictions = repo.list_jurisdictions()
    affected = [
        row.code for row in jurisdictions
        if proposal.jurisdiction_code in repo.jurisdiction_chain(row.code)
    ]
    if not affected:
        raise ValueError("The rule jurisdiction is not installed in the policy repository.")
    boundaries = {proposal.effective_from}
    for rule in existing:
        for boundary in (rule.effective_from, rule.effective_to):
            if boundary is not None and boundary >= proposal.effective_from and (
                proposal.effective_to is None or boundary < proposal.effective_to
            ):
                boundaries.add(boundary)
    for jurisdiction in affected:
        chain = repo.jurisdiction_chain(jurisdiction)
        for boundary in sorted(boundaries):
            applicable = [
                rule for rule in existing
                if rule.program_code == proposal.program_code
                and rule.jurisdiction_code in chain
                and rule.effective_from <= boundary
                and (rule.effective_to is None or boundary < rule.effective_to)
            ]
            if rule_set_conflict([*applicable, proposal]):
                raise RulePublicationConflict(
                    f"Rules conflict for {proposal.program_code} in {jurisdiction} "
                    f"on {boundary}; no policy was changed."
                )


class RulePublicationService:
    """Uses the app's existing Owner identity, source retrieval and repository."""

    def __init__(
        self,
        repo: PublishedRulesRepositoryProtocol,
        source_retriever: SourceTextRetriever | None = None,
    ) -> None:
        self.repo = repo
        self.retriever = source_retriever or ApprovedSourceRetriever(
            allowed_hosts=load_approved_source_hosts(repo),
        )

    @staticmethod
    def _owner(principal: StaffPrincipal) -> None:
        if not can_publish_policy(principal):
            raise PermissionError("Only the Owner in the platform-owner organization may activate.")

    def prepare(
        self, request: RuleActivationRequest, principal: StaffPrincipal,
    ) -> tuple[RuleActivationReport, PublishedRuleRecord | None]:
        self._owner(principal)
        item = get_rules_corpus_item(request.collection, request.source_item_id)
        report = RuleActivationReport(
            valid=False, issues=[], source_item_id=request.source_item_id,
            source_record_digest=request.expected_source_digest,
        )
        if item is None:
            report.issues.append("The source item does not exist in the pinned corpus.")
            return report, None
        report.program_code = item.get("program_code")
        report.jurisdiction_code = item.get("jurisdiction_code")
        if item["source_record_digest"] != request.expected_source_digest:
            report.issues.append("The reviewed source digest no longer matches.")
        source_expression = item.get("z3_logic")
        if not source_expression or not isinstance(source_expression, str):
            report.issues.append("This source representation has no executable expression.")
        if not item.get("program_code") or not item.get("jurisdiction_code"):
            report.issues.append(
                "This source representation lacks program or jurisdiction identity."
            )
        if not item.get("citation"):
            report.issues.append("This source representation has no policy citation.")
        if not item.get("source_record_id"):
            report.issues.append("This source representation has no rule identity.")
        if report.issues:
            return report, None
        verified: list[dict[str, str]] = []
        documents: dict[str, str] = {}
        for authority in request.authorities:
            try:
                if authority.url not in documents:
                    documents[authority.url] = self.retriever.retrieve_text(authority.url)
                text = documents[authority.url]
                if not source_contains_exact_excerpt(text, authority.quote):
                    report.issues.append("An authority quotation was not found in its source.")
                    continue
                verified.append({
                    "url": authority.url, "quote": authority.quote,
                    "retrieved_text_digest": _digest(text),
                })
            except SourceEvidenceError as exc:
                report.issues.append(f"{exc.code}: {exc.public_message}")
        if report.issues:
            return report, None
        from policy_system.read_and_change_rules.rules_corpus.source_rule_corpus import (
            rules_corpus_summary,
        )

        source = rules_corpus_summary()["source"]
        now = datetime.now(UTC)
        try:
            proposal = PublishedRuleRecord(
                local_revision_id=str(uuid4()), publication_id=str(uuid4()),
                rule_id=str(item["source_record_id"]), version=1,
                program_code=str(item["program_code"]),
                jurisdiction_code=str(item["jurisdiction_code"]),
                calculation_program=request.calculation_program,
                source_repository=source["repository"],
                source_record_id=item["item_id"], source_revision=source["revision"],
                source_collection=request.collection,
                source_digest=item["source_record_digest"],
                source_owner_product=item.get("owner_product") or source["source_owner_product"],
                source_expression=str(source_expression),
                executable_expression=request.executable_expression,
                transformation_explanation=request.transformation_explanation,
                bindings=request.bindings, effective_from=request.effective_from,
                effective_to=request.effective_to, recorded_from=now,
                citations=[str(item["citation"])],
                authority_source_urls=list(documents),
                authority_evidence_digest=_digest(verified),
                authority_evidence=[
                    PublishedRuleAuthorityEvidence.model_validate(evidence) for evidence in verified
                ],
                approved_by=principal.subject, approved_at=now,
            )
            validate_activation_parameters(proposal, self.repo, now)
            self.repo.published_rule_store().check(
                proposal, request.expected_previous_revision_id, self.repo,
            )
        except (ValueError, UnsupportedRuleExpression) as exc:
            report.issues.append(str(exc))
            return report, None
        report.valid = True
        return report, proposal

    def activate(
        self, request: RuleActivationRequest, principal: StaffPrincipal,
    ) -> RuleActivationReport:
        report, proposal = self.prepare(request, principal)
        if proposal is None:
            return report
        store = self.repo.published_rule_store()
        report.published_revision = store.publish(
            proposal, request.expected_previous_revision_id, self.repo,
        )
        return report
