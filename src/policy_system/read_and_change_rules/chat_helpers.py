from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from policy_system.decide_eligibility.rules.figure_years import figure_year_notes
from policy_system.read_and_change_rules.chat_models import (
    ChatRequest,
    CitedSourceItem,
    RuleSuggestionItem,
    TermHelpItem,
    _authority_tier_label,
    _fmt_cents_two_dec,
    _short_citation_badge,
    _tokenize_content_stems,
    rank_chapters_over_stored_rules,
)
from policy_system.stored_records.repository import (
    ParameterRecord,
    PolicyChapterRecord,
    PolicyRepositoryProtocol,
    compute_sha256_hex,
    verify_parameter_against_quote,
)

if TYPE_CHECKING:
    from policy_system.connect_software.http_api import HumanCenteredEvaluationResponse


class ChatHelpersMixin:
    """Rule suggestion, glossary, source-item, and deterministic paragraph helpers."""

    _repo: PolicyRepositoryProtocol

    def suggest_rules(
        self,
        query: str,
        jurisdiction: str,
        as_of: date,
    ) -> list[RuleSuggestionItem]:
        q = query.strip()
        if len(q) < 2:
            chapters = self._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)[:4]
        else:
            chapters, _ = rank_chapters_over_stored_rules(
                repo=self._repo,
                query=q,
                as_of=as_of,
                jurisdiction=jurisdiction,
                limit=4,
            )
        return [
            RuleSuggestionItem(
                slug=ch.slug,
                program=ch.program,
                jurisdiction_code=ch.jurisdiction_code,
                citation=ch.citation,
                short_badge=_short_citation_badge(ch.citation),
                title=ch.title,
            )
            for ch in chapters
        ]

    def list_terms(self, jurisdiction: str, as_of: date) -> list[TermHelpItem]:
        chapters = self._repo.list_chapters(as_of=as_of, jurisdiction=jurisdiction)
        by_prog = {c.program: c for c in chapters}
        terms: list[TermHelpItem] = []
        mapping = [
            ("BBCE", "SNAP", "Broad-Based Categorical Eligibility"),
            ("excess shelter deduction", "SNAP", "SNAP Excess Shelter Deduction"),
            ("MAGI", "Medicaid", "Modified Adjusted Gross Income"),
            ("IRC 7216", "VITA", "Taxpayer Consent Firewall (26 U.S.C. sec. 7216)"),
            ("refund shield", "Cross Program", "12-Month Tax Refund Exclusion (26 U.S.C. sec. 6409)"),
        ]
        for key, prog, label in mapping:
            ch = by_prog.get(prog)
            if ch is not None:
                terms.append(
                    TermHelpItem(
                        term=key,
                        title=label,
                        plain_definition=ch.public_summary,
                        citation=ch.citation,
                        slug=ch.slug,
                    )
                )
        return terms

    def _build_source_item(
        self,
        ch: PolicyChapterRecord,
        as_of: date,
        compare_as_of: date | None,
        is_background: bool = False,
    ) -> CitedSourceItem:
        params = self._repo.list_chapter_parameters(chapter_id=ch.chapter_id, as_of=as_of)
        prior_params: list[ParameterRecord] = []
        if compare_as_of is not None:
            prior_ch = self._repo.get_chapter_by_slug(
                slug=ch.slug,
                as_of=compare_as_of,
                jurisdiction=ch.jurisdiction_code,
            )
            if prior_ch is not None:
                prior_params = self._repo.list_chapter_parameters(
                    chapter_id=prior_ch.chapter_id,
                    as_of=compare_as_of,
                )
        # The check passes only when each stored figure's quote holds that figure; a chapter
        # with no stored figure has nothing to check, so it gets no result either way.
        quote_ok = (
            all(verify_parameter_against_quote(p)[0] for p in params) if params else None
        )
        return CitedSourceItem(
            slug=ch.slug,
            program=ch.program,
            jurisdiction_code=ch.jurisdiction_code,
            authority_label=_authority_tier_label(ch.jurisdiction_code),
            citation=ch.citation,
            short_badge=_short_citation_badge(ch.citation),
            title=ch.title,
            effective_from=ch.effective_from,
            effective_to=ch.effective_to,
            verbatim_authority=ch.verbatim_authority,
            verbatim_sha256=compute_sha256_hex(ch.verbatim_authority),
            public_summary=ch.public_summary,
            practitioner_guide=ch.practitioner_guide,
            source_url=ch.source_url,
            quote_check_passed=quote_ok,
            parameters=params,
            prior_parameters=prior_params,
            is_background_only=is_background,
            figure_year_notes=figure_year_notes(params, as_of),
        )

    def _compose_deterministic_paragraphs(
        self,
        req: ChatRequest,
        sources: list[CitedSourceItem],
        eval_resp: HumanCenteredEvaluationResponse | None,
        unanswered_parts: list[str],
    ) -> list[str]:
        paras: list[str] = []
        q_stems = set(_tokenize_content_stems(req.message))

        if eval_resp is not None:
            snap_card = next((c for c in eval_resp.program_cards if c.program == "SNAP"), None)
            cite_suffix = f" [cite:{sources[0].slug}]" if sources else ""
            cliff_query = bool(q_stems & {"cliff", "ineligible", "raise", "increas", "stop"})
            if cliff_query and eval_resp.snap_cliff_proof:
                cp = eval_resp.snap_cliff_proof
                if (
                    cp.currently_eligible
                    and cp.max_safe_additional_wages_cents is not None
                    and cp.cliff_trigger_monthly_wages_cents is not None
                ):
                    paras.append(
                        f"Under {req.jurisdiction.upper()} rules on {req.as_of_date.isoformat()}, "
                        f"this household stays eligible for SNAP up to "
                        f"{_fmt_cents_two_dec(cp.max_safe_additional_wages_cents)} in additional "
                        f"monthly wages. SNAP eligibility stops when monthly earned income reaches "
                        f"{_fmt_cents_two_dec(cp.cliff_trigger_monthly_wages_cents)} "
                        f"({cp.binding_constraint or 'statutory ceiling'}).{cite_suffix}"
                    )
                elif eval_resp.snap_z3_proof and eval_resp.snap_z3_proof.violated_rule_ids:
                    violated = ", ".join(eval_resp.snap_z3_proof.violated_rule_ids)
                    paras.append(
                        "This household is currently ineligible for SNAP "
                        f"({violated}).{cite_suffix}"
                    )
            elif snap_card is not None and bool(
                q_stems & {"snap", "shelter", "benefit", "allotment"}
            ):
                paras.append(
                    f"For the attached {req.jurisdiction.upper()} household as of "
                    f"{req.as_of_date.isoformat()}, SNAP status is {snap_card.status} "
                    f"({snap_card.monthly_display}/mo). {snap_card.explanation}{cite_suffix}"
                )
            else:
                paras.append(
                    f"For the attached {req.jurisdiction.upper()} household as of "
                    f"{req.as_of_date.isoformat()}: {eval_resp.headline_summary}{cite_suffix}"
                )
            if eval_resp.next_best_action:
                paras.append(eval_resp.next_best_action)

        for src in sources[:3]:
            guidance = (
                src.public_summary
                if req.audience == "public"
                else (src.practitioner_guide or src.public_summary)
            )
            paras.append(f"{src.title}: {src.public_summary} [cite:{src.slug}]")
            if req.audience != "public" and src.practitioner_guide:
                paras.append(f"Practitioner verification rule: {guidance} [cite:{src.slug}]")

        if unanswered_parts:
            paras.append(
                f"No stored rule or source covers: {', '.join(repr(p) for p in unanswered_parts)}. "
                "Escalate that question to policy staff."
            )
        return paras
