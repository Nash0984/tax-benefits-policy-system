from __future__ import annotations

from datetime import date
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from policy_system.chat import GroundedPolicyChatOrchestrator
from policy_system.repository import (
    ChapterRevisionDraft,
    ParameterRecord,
    ParameterRevisionDraft,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    compute_sha256_hex,
    verify_parameter_against_quote,
)
from policy_system.settings import PolicySystemSettings
from policy_system.source_evidence import (
    ApprovedSourceRetriever,
    SourceEvidenceError,
    SourceTextRetriever,
    load_approved_source_hosts,
    source_contains_exact_excerpt,
)
from policy_system.staff_auth import StaffPrincipal, can_publish_policy
from policy_system.verification import (
    ParameterConsistencyReport,
    verify_chapter_parameter_consistency,
)


class StudioPublishRequest(BaseModel):
    draft: ChapterRevisionDraft
    candidate_params: dict[str, int] | None = None
    parameter_candidates: list[ParameterRevisionDraft] = Field(
        default_factory=list,
        max_length=100,
    )


class StudioCheckRequest(BaseModel):
    draft: ChapterRevisionDraft | None = None
    candidate_params: dict[str, int] = Field(default_factory=dict)
    parameter_candidates: list[ParameterRevisionDraft] = Field(
        default_factory=list,
        max_length=100,
    )


class StudioDraftRequest(BaseModel):
    draft: ChapterRevisionDraft
    provider: Literal["ollama", "anthropic", "gemini", "openai"]
    model: str | None = Field(default=None, min_length=1, max_length=200)
    external_provider_consent: bool = False


class StudioDraftResponse(BaseModel):
    draft: ChapterRevisionDraft
    parameter_candidates: list[ParameterRevisionDraft] = Field(default_factory=list)
    provider: str
    model: str


class StudioStatusResponse(BaseModel):
    edits_allowed: bool
    owner_required: bool = True
    message: str | None = None


class PolicyAuthoringService:
    """Validates source-backed policy proposals before human-authorized publication."""

    def __init__(
        self,
        repo: PolicyRepositoryProtocol,
        chat: GroundedPolicyChatOrchestrator,
        settings: PolicySystemSettings,
        source_retriever: SourceTextRetriever | None = None,
    ) -> None:
        self._repo = repo
        self._chat = chat
        self._settings = settings
        self._source_retriever = source_retriever or ApprovedSourceRetriever(
            allowed_hosts=load_approved_source_hosts(repo),
        )

    def status(self) -> StudioStatusResponse:
        return StudioStatusResponse(
            edits_allowed=False,
            message="Public checks are available. Publishing requires Owner sign-in.",
        )

    def draft_revision(self, request: StudioDraftRequest) -> StudioDraftResponse:
        proposal = self._chat.draft_rule_revision(
            draft=request.draft,
            provider=request.provider,
            model=request.model,
            external_provider_consent=request.external_provider_consent,
        )
        draft = request.draft.model_copy(
            update={
                "title": proposal.title,
                "public_summary": proposal.public_summary,
                "practitioner_guide": proposal.practitioner_guide,
            }
        )
        check = self.check_revision(draft, proposal.parameter_candidates)
        if not check.is_consistent:
            raise ValueError(
                "Draft blocked; review these source and consistency problems: "
                + "; ".join(check.violations)
            )
        model = request.model or {
            "anthropic": self._settings.default_claude_model,
            "gemini": self._settings.default_gemini_model,
            "openai": self._settings.default_openai_model,
        }.get(request.provider, request.provider)
        return StudioDraftResponse(
            draft=draft,
            parameter_candidates=proposal.parameter_candidates,
            provider=request.provider,
            model=model,
        )

    def _revision_violations(
        self,
        draft: ChapterRevisionDraft,
        candidates: list[ParameterRevisionDraft],
    ) -> list[str]:
        violations: list[str] = []
        if draft.effective_to is not None and draft.effective_to <= draft.effective_from:
            violations.append("The rule end date must be after its start date.")
        source_url = urlsplit(draft.source_url)
        if (
            source_url.scheme != "https"
            or not source_url.hostname
            or source_url.username
            or source_url.password
            or source_url.fragment
        ):
            violations.append(
                "The source link must be HTTPS without credentials or fragments."
            )
        verified_source_text: str | None = None
        source_error_code: str | None = None
        source_error_message: str | None = None
        if any(candidate.source_url == draft.source_url for candidate in candidates):
            try:
                verified_source_text = self._source_retriever.retrieve_text(draft.source_url)
            except SourceEvidenceError as exc:
                source_error_code = exc.code
                source_error_message = exc.public_message
            except Exception:
                source_error_code = "SOURCE_FETCH_FAILED"
                source_error_message = "The approved source page could not be retrieved."

        known_jurisdictions = {item.code for item in self._repo.list_jurisdictions()}
        if draft.jurisdiction_code not in known_jurisdictions:
            violations.append(f"Unsupported jurisdiction code '{draft.jurisdiction_code}'.")
        active_chapters = self._repo.list_chapters(
            as_of=draft.effective_from,
            jurisdiction=draft.jurisdiction_code,
        )
        supported_programs = {chapter.program for chapter in active_chapters}
        if draft.program not in supported_programs:
            violations.append(
                f"Unsupported program '{draft.program}' for this jurisdiction and date."
            )

        source_chapter = self._repo.get_chapter_by_slug(
            slug=draft.slug,
            as_of=draft.effective_from,
            jurisdiction=draft.jurisdiction_code,
        )
        supported: dict[tuple[str, str], str] = {}
        if source_chapter is not None:
            supported = {
                (item.param_key, item.dimension): item.unit
                for item in self._repo.list_chapter_parameters(
                    source_chapter.chapter_id,
                    draft.effective_from,
                )
            }
            if source_chapter.program != draft.program:
                violations.append(
                    f"Rule ID '{draft.slug}' belongs to '{source_chapter.program}', "
                    f"not '{draft.program}'."
                )

        seen_pairs: set[tuple[str, str]] = set()
        candidate_values: dict[str, int] = {}
        for candidate in candidates:
            pair = (candidate.param_key, candidate.dimension)
            if pair in seen_pairs:
                violations.append(
                    "Conflicting duplicate candidate for "
                    f"{candidate.param_key} ({candidate.dimension})."
                )
            seen_pairs.add(pair)
            if candidate.jurisdiction_code != draft.jurisdiction_code:
                violations.append(
                    f"Parameter {candidate.param_key} uses jurisdiction "
                    f"'{candidate.jurisdiction_code}', not '{draft.jurisdiction_code}'."
                )
            if (
                candidate.effective_from != draft.effective_from
                or candidate.effective_to != draft.effective_to
            ):
                violations.append(
                    f"Parameter {candidate.param_key} dates must match the rule revision dates."
                )
            if candidate.citation != draft.citation:
                violations.append(
                    f"Parameter {candidate.param_key} citation must match the reviewed rule source."
                )
            if candidate.source_url != draft.source_url:
                violations.append(
                    f"Parameter {candidate.param_key} link must match the reviewed rule source."
                )
            if candidate.source_quote not in draft.verbatim_authority:
                violations.append(
                    f"Parameter {candidate.param_key} evidence must be an exact "
                    "excerpt from the rule source."
                )
            if candidate.source_url == draft.source_url:
                if source_error_code is not None:
                    violations.append(
                        f"Parameter {candidate.param_key} source evidence could not be "
                        f"verified ({source_error_code}): {source_error_message}"
                    )
                elif verified_source_text is None or not source_contains_exact_excerpt(
                    verified_source_text,
                    candidate.source_quote,
                ):
                    violations.append(
                        f"Parameter {candidate.param_key} excerpt is not present in the "
                        "retrieved source content."
                    )
            expected_unit = supported.get(pair)
            if expected_unit is None:
                violations.append(
                    f"Unsupported parameter {candidate.param_key} ({candidate.dimension}); "
                    "the evaluator does not yet recognize this parameter shape."
                )
            elif candidate.unit != expected_unit:
                violations.append(
                    f"Parameter {candidate.param_key} ({candidate.dimension}) must use "
                    f"the stored unit '{expected_unit}', not '{candidate.unit}'."
                )

            parameter = ParameterRecord(
                param_id="candidate",
                chapter_id=source_chapter.chapter_id if source_chapter else "candidate",
                jurisdiction_code=candidate.jurisdiction_code,
                param_key=candidate.param_key,
                dimension=candidate.dimension,
                value_int=candidate.value_int,
                unit=candidate.unit,
                effective_from=candidate.effective_from,
                effective_to=candidate.effective_to,
                citation=candidate.citation,
                source_quote=candidate.source_quote,
                source_url=candidate.source_url,
                checked_date=date.today(),
                quote_sha256=compute_sha256_hex(candidate.source_quote),
            )
            quote_ok, quote_message = verify_parameter_against_quote(parameter)
            if not quote_ok:
                violations.append(quote_message)
            candidate_values[candidate.param_key] = candidate.value_int

        if candidates and source_chapter is None:
            violations.append(
                "Parameter proposals require an existing evaluator-supported rule to revise."
            )

        active_values: dict[str, int] = {}
        if draft.jurisdiction_code in known_jurisdictions:
            parameter_shapes: set[tuple[str, str]] = set()
            for chapter in active_chapters:
                for parameter in self._repo.list_chapter_parameters(
                    chapter.chapter_id,
                    draft.effective_from,
                ):
                    parameter_shapes.add((parameter.param_key, parameter.dimension))
            resolved = self._repo.resolve_parameters(
                jurisdiction=draft.jurisdiction_code,
                as_of=draft.effective_from,
                keys_and_dimensions=sorted(parameter_shapes),
            )
            active_values.update(
                {parameter.param_key: parameter.value_int for parameter in resolved.values()}
            )
        active_values.update(candidate_values)
        consistency = verify_chapter_parameter_consistency(active_values)
        violations.extend(consistency.violations)
        return list(dict.fromkeys(violations))

    def check_revision(
        self,
        draft: ChapterRevisionDraft | None,
        candidates: list[ParameterRevisionDraft],
        candidate_params: dict[str, int] | None = None,
    ) -> ParameterConsistencyReport:
        """Checks source evidence and formal rules without publishing anything."""
        if draft is None:
            return verify_chapter_parameter_consistency(candidate_params or {})
        violations = self._revision_violations(draft, candidates)
        if candidate_params:
            violations.extend(
                verify_chapter_parameter_consistency(candidate_params).violations
            )
        return ParameterConsistencyReport(
            is_consistent=not violations,
            violations=list(dict.fromkeys(violations)),
        )

    def publish_revision(
        self,
        draft: ChapterRevisionDraft,
        candidate_params: dict[str, int] | None = None,
        candidates: list[ParameterRevisionDraft] | None = None,
        *,
        principal: StaffPrincipal | None = None,
    ) -> PolicyChapterRecord:
        if principal is None or not can_publish_policy(principal):
            raise PermissionError("Only the signed-in Owner may publish policy revisions.")
        if candidate_params:
            raise ValueError(
                "Bare parameter values cannot be published. Provide typed candidates with "
                "their jurisdiction, effective dates, unit, citation, and exact source quote."
            )
        typed_candidates = candidates or []
        check = self.check_revision(draft, typed_candidates, candidate_params)
        if not check.is_consistent:
            raise ValueError("; ".join(check.violations))
        return self._repo.publish_chapter_revision(draft, typed_candidates)
