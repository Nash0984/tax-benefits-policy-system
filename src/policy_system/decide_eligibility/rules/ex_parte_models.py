"""
Deterministic Individual-Level Medicaid & Cross-Program Ex Parte Renewal Engine (42 CFR sec. 435.916):
  - Individual-level MAGI ex parte sweep (children 0-1/1-5/6-18, pregnant/postpartum, Section 1931
    parents/caretakers incl. TX TP 08, and expansion/1115 adults) so verified children auto-renew
    even when another household member requires Tier-2 discrepancy resolution.
  - Non-MAGI Aged, Blind, and Disabled (ABD) ex parte sweep (42 CFR sec. 435.916(b)): categorical
    SSI match, fixed SSA/pension income check, and electronic Asset Verification System (AVS)
    check with configurable proximity buffer ($300 default per Texas Works Handbook AVS rules).
  - Asymmetric Reasonable Compatibility (42 CFR sec. 435.952(c)): configurable integer basis-point
    tolerance (1000 bps = 10% standard, 2000 bps = 20% unwinding option) applied asymmetrically
    when attested income <= limit and electronic income > limit.
  - Post-OBBBA P.L. 119-21 secs. 71107 & 71119 (42 U.S.C. sec. 1396a(e)(14)(L)): 6-month expansion
    adult redetermination cadence (44 states) with ex parte $580/mo FLSA wage or 80-hour match and
    30-calendar-day cure protection vs. 12-month child, pregnant/caretaker, ABD, and non-expansion tracks.
  - Grade-6 bilingual (English FK <= 6.0, Spanish Fernandez-Huerta >= 60.0) EX_PARTE_NO_ACTION_NOTICE
    and PRE_POPULATED_RENEWAL_GAP_PACKET communications plus CMS ex parte funnel telemetry.
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from policy_system.decide_eligibility.rules.change_reporting import (
    OBBBA_CURE_PERIOD_DAYS,
)
from policy_system.decide_eligibility.rules.evaluator import (
    resolve_scaled_fpl_monthly_cents,
)
from policy_system.stored_records.repository import (
    PolicyRepositoryProtocol,
    ResolvedParameters,
)
from policy_system.work_a_case.notices.generator import (
    NoticeLanguageMode,
    NoticeLintReport,
    lint_notice_text,
)

AUTHORIZATION_BOUNDARY_NOTICE = (
    "Calculation is not authorization: official eligibility decisions remain with the "
    "administering public agency."
)

DEFAULT_REASONABLE_COMPATIBILITY_BPS = 1_000  # 10.00%
DEFAULT_AVS_PROXIMITY_BUFFER_CENTS = 30_000  # $300.00 proximity check
DEFAULT_MINUTES_SAVED_PER_EX_PARTE_MEMBER = 35

ExPartePathway = Literal[
    "CONTINUOUS_POSTPARTUM_PROTECTED",
    "MAGI_CHILD",
    "MAGI_PREGNANT",
    "MAGI_PARENT_CARETAKER",
    "MAGI_EXPANSION_ADULT",
    "NON_MAGI_ABD_SSI_CATEGORICAL",
    "NON_MAGI_ABD_INCOME_AND_AVS",
    "NON_EXPANSION_ADULT_COVERAGE_GAP",
]

ExParteDisposition = Literal[
    "EX_PARTE_AUTO_RENEWED",
    "CHIP_CONTINUITY_AUTO_TRANSITION",
    "PRE_POPULATED_RENEWAL_FORM_REQUIRED",
    "ACA_MARKETPLACE_ACCOUNT_TRANSFER",
]

ReasonableCompatibilityOutcome = Literal[
    "NOT_NEEDED_BOTH_WITHIN_LIMIT",
    "ELECTRONIC_ONLY_VERIFIED_WITHIN_LIMIT",
    "REASONABLE_COMPATIBILITY_ACCEPTED",
    "DISCREPANCY_EXCEEDS_THRESHOLD_TIER2",
    "ASYMMETRIC_ATTESTED_OVER_LIMIT",
    "MISSING_INCOME_DATA",
]


class MemberExParteOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    person_id: str
    pathway: ExPartePathway
    disposition: ExParteDisposition
    renewal_cadence_months: int
    next_renewal_date: date
    statutory_income_limit_monthly_cents: int
    attested_monthly_income_cents: int | None = None
    electronic_monthly_income_cents: int | None = None
    reasonable_compatibility_status: ReasonableCompatibilityOutcome
    discrepancy_bps: int | None = None
    non_magi_resource_limit_cents: int | None = None
    non_magi_verified_resources_cents: int | None = None
    avs_within_safe_margin: bool | None = None
    obbba_6_month_subject: bool = False
    obbba_community_engagement_met_ex_parte: bool | None = None
    data_sources_used: list[str] = Field(default_factory=list)
    requested_gap_fields: list[str] = Field(default_factory=list)
    tier2_clarification_prompt: str | None = None
    citation: str


class ExParteCommunicationArtifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_type: Literal["EX_PARTE_NO_ACTION_NOTICE", "PRE_POPULATED_RENEWAL_GAP_PACKET"]
    covered_person_ids: list[str]
    response_due_date: date | None = None
    reinstatement_window_days: int = 90
    prefilled_verified_facts: dict[str, Any] = Field(default_factory=dict)
    requested_gap_items: list[str] = Field(default_factory=list)
    english_headline: str
    english_paragraphs: list[str]
    english_lint_report: NoticeLintReport
    spanish_headline: str | None = None
    spanish_paragraphs: list[str] = Field(default_factory=list)
    spanish_lint_report: NoticeLintReport | None = None


class CrossProgramRenewalAlignment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snap_corroboration_used: bool
    tanf_corroboration_used: bool
    can_align_snap_and_medicaid_clock: bool
    alignment_note: str


class ExParteFunnelMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_members_evaluated: int
    ex_parte_auto_renewed_count: int
    magi_auto_renewed_count: int
    non_magi_abd_auto_renewed_count: int
    chip_auto_transition_count: int
    reasonable_compatibility_applied_count: int
    pre_populated_form_required_count: int
    marketplace_account_transfer_count: int
    member_ex_parte_rate_bps: int
    estimated_caseworker_minutes_saved: int


class ExParteRenewalReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    jurisdiction: str
    state_jurisdiction: str
    as_of_date: date
    reasonable_compatibility_bps: int
    avs_proximity_buffer_cents: int
    household_disposition: Literal[
        "ALL_MEMBERS_AUTO_RENEWED_NO_ACTION",
        "SPLIT_HOUSEHOLD_PARTIAL_AUTO_RENEWED_AND_GAP_FORM",
        "PRE_POPULATED_GAP_FORM_OR_TRANSFER_REQUIRED",
    ]
    member_outcomes: list[MemberExParteOutcome]
    no_action_notice: ExParteCommunicationArtifact | None = None
    pre_populated_gap_packet: ExParteCommunicationArtifact | None = None
    cross_program_alignment: CrossProgramRenewalAlignment
    funnel_metrics: ExParteFunnelMetrics
    requires_human_authorization: bool = True
    authorization_notice: str = AUTHORIZATION_BOUNDARY_NOTICE


def _add_calendar_months(base_date: date, months: int) -> date:
    total_m = (base_date.year * 12 + (base_date.month - 1)) + max(0, months)
    yr = total_m // 12
    mo = (total_m % 12) + 1
    last_day = calendar.monthrange(yr, mo)[1]
    return date(yr, mo, min(base_date.day, last_day))


def _fmt_dollars(cents: int) -> str:
    dollars, rem = divmod(abs(cents), 100)
    sign = "-" if cents < 0 else ""
    return f"{sign}${dollars:,}.{rem:02d}"


def _resolve_params(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    specs: list[tuple[str, str]],
) -> ResolvedParameters:
    res = ResolvedParameters(
        repo.resolve_parameters(jurisdiction, as_of_date, specs), jurisdiction=jurisdiction, as_of=as_of_date
    )
    missing = [sp for sp in specs if sp not in res]
    if missing and jurisdiction != "us":
        for sp, rec in repo.resolve_parameters("us", as_of_date, missing).items():
            if sp not in res:
                res[sp] = rec
    return res


def _resolve_fpl_monthly(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    hh_size: int,
) -> int:
    fpl, _, err = resolve_scaled_fpl_monthly_cents(repo, jurisdiction, as_of_date, max(1, hh_size))
    if err or fpl is None:
        fpl, _, _ = resolve_scaled_fpl_monthly_cents(repo, "us", as_of_date, max(1, hh_size))
    return fpl or 130_500


def _build_no_action_notice(
    *,
    jurisdiction: str,
    as_of_date: date,
    renewed_outcomes: list[MemberExParteOutcome],
    verified_monthly_income_cents: int,
    language: NoticeLanguageMode,
) -> ExParteCommunicationArtifact:
    member_ids = [o.person_id for o in renewed_outcomes]
    earliest_next = min(o.next_renewal_date for o in renewed_outcomes)
    inc_str = _fmt_dollars(verified_monthly_income_cents)
    next_iso = earliest_next.isoformat()
    as_of_iso = as_of_date.isoformat()

    en_head = f"Good news. Medicaid health care continues through {next_iso}."
    en_paras = [
        f"Good news. Medicaid health care continues as of {as_of_iso} through {next_iso}.",
        "You do not need to send any form or proof right now.",
        f"We renewed your health care from records on file showing monthly pay of {inc_str} under 42 CFR 435.916.",
        "Only contact your local office if your pay or home size changes, or if you want a fair hearing.",
    ]
    en_lint = lint_notice_text(en_paras, language="en", jurisdiction=jurisdiction)

    es_head: str | None = None
    es_paras: list[str] = []
    es_lint: NoticeLintReport | None = None
    if language in ("es", "bilingual"):
        es_head = f"Buenas noticias. Su salud de Medicaid sigue hasta el {next_iso}."
        es_paras = [
            f"Buenas noticias. Su salud de Medicaid sigue al {as_of_iso} hasta el {next_iso}.",
            "No necesita enviar ningun formulario ni pruebas ahora.",
            f"Renovamos su cobertura con datos en archivo de pago mensual de {inc_str} bajo 42 CFR 435.916.",
            "Solo llame a su oficina local si cambia su pago o su hogar, o si pide una vista justa.",
        ]
        es_lint = lint_notice_text(es_paras, language="es", jurisdiction=jurisdiction)

    return ExParteCommunicationArtifact(
        artifact_type="EX_PARTE_NO_ACTION_NOTICE",
        covered_person_ids=member_ids,
        response_due_date=None,
        prefilled_verified_facts={
            "verified_monthly_income_cents": verified_monthly_income_cents,
            "next_renewal_date": next_iso,
            "renewed_person_ids": member_ids,
        },
        requested_gap_items=[],
        english_headline=en_head,
        english_paragraphs=en_paras,
        english_lint_report=en_lint,
        spanish_headline=es_head,
        spanish_paragraphs=es_paras,
        spanish_lint_report=es_lint,
    )


def _build_pre_populated_gap_packet(
    *,
    jurisdiction: str,
    as_of_date: date,
    pending_outcomes: list[MemberExParteOutcome],
    auto_renewed_ids: list[str],
    prefilled_facts: dict[str, Any],
    language: NoticeLanguageMode,
) -> ExParteCommunicationArtifact:
    pending_ids = [o.person_id for o in pending_outcomes]
    due_dt = date.fromordinal(as_of_date.toordinal() + OBBBA_CURE_PERIOD_DAYS)
    due_iso = due_dt.isoformat()
    gap_items: list[str] = []
    seen_gaps: set[str] = set()
    for out in pending_outcomes:
        for gf in out.requested_gap_fields:
            label = f"{out.person_id}:{gf}"
            if label not in seen_gaps:
                seen_gaps.add(label)
                gap_items.append(label)
        if out.tier2_clarification_prompt and out.tier2_clarification_prompt not in seen_gaps:
            seen_gaps.add(out.tier2_clarification_prompt)
            gap_items.append(out.tier2_clarification_prompt)

    en_head = f"Please check one item by {due_iso} to finish your Medicaid renewal."
    en_paras = [
        f"We filled in the facts we already have for your Medicaid check on {as_of_date.isoformat()}.",
        f"Please reply by {due_iso} with only the missing proof listed on your pre-filled form under 42 CFR 435.916.",
        "Your current health care stays active while we check your reply.",
        "If coverage ends, you have 90 days to send proof without a new form, and you can ask for a fair hearing.",
    ]
    if auto_renewed_ids:
        en_paras.insert(
            1,
            "Other eligible people in your home are already renewed and need no extra proof.",
        )
    en_lint = lint_notice_text(en_paras, language="en", jurisdiction=jurisdiction)

    es_head: str | None = None
    es_paras: list[str] = []
    es_lint: NoticeLintReport | None = None
    if language in ("es", "bilingual"):
        es_head = f"Confirme un dato antes del {due_iso} para su renovacion de Medicaid."
        es_paras = [
            f"Llenamos los datos que ya tenemos para su revision de Medicaid el {as_of_date.isoformat()}.",
            f"Responda antes del {due_iso} solo con la prueba faltante en su hoja prellenada bajo 42 CFR 435.916.",
            "Su cobertura de salud sigue activa mientras revisamos su respuesta.",
            "Si termina su ayuda, tiene 90 dias para enviar pruebas sin solicitud nueva y puede pedir una vista justa.",
        ]
        if auto_renewed_ids:
            es_paras.insert(
                1,
                "Las otras personas elegibles en su hogar ya fueron renovadas sin mas pruebas.",
            )
        es_lint = lint_notice_text(es_paras, language="es", jurisdiction=jurisdiction)

    return ExParteCommunicationArtifact(
        artifact_type="PRE_POPULATED_RENEWAL_GAP_PACKET",
        covered_person_ids=pending_ids,
        response_due_date=due_dt,
        reinstatement_window_days=90,
        prefilled_verified_facts=prefilled_facts,
        requested_gap_items=gap_items,
        english_headline=en_head,
        english_paragraphs=en_paras,
        english_lint_report=en_lint,
        spanish_headline=es_head,
        spanish_paragraphs=es_paras,
        spanish_lint_report=es_lint,
    )


