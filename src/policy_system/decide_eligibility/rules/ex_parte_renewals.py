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

from typing import Literal

from policy_system.decide_eligibility.rules.change_reporting import (
    OBBBA_FLSA_MONTHLY_WAGE_EQUIVALENT_CENTS,
    is_person_subject_to_obbba_medicaid_6_month_rules,
    person_meets_obbba_community_engagement,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
)
from policy_system.decide_eligibility.rules.evaluator_params import resolve_chip_child_limit
from policy_system.decide_eligibility.rules.ex_parte_models import (
    AUTHORIZATION_BOUNDARY_NOTICE,
    DEFAULT_AVS_PROXIMITY_BUFFER_CENTS,
    DEFAULT_MINUTES_SAVED_PER_EX_PARTE_MEMBER,
    DEFAULT_REASONABLE_COMPATIBILITY_BPS,
    CrossProgramRenewalAlignment,
    ExParteCommunicationArtifact,
    ExParteDisposition,
    ExParteFunnelMetrics,
    ExPartePathway,
    ExParteRenewalReport,
    MemberExParteOutcome,
    ReasonableCompatibilityOutcome,
    _add_calendar_months,
    _build_no_action_notice,
    _build_pre_populated_gap_packet,
    _fmt_dollars,
    _resolve_fpl_monthly,
    _resolve_params,
)
from policy_system.decide_eligibility.rules.healthcare_ir import (
    resolve_effective_adult_medicaid_ceiling_cents,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.decide_eligibility.rules.ir_household_bundle import (
    prune_household_program_unknowns,
)
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    compile_program_countable_resources,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol
from policy_system.work_a_case.notices.generator import (
    NoticeLanguageMode,
)


def evaluate_ex_parte_renewal(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    *,
    electronic_monthly_income_cents: int | None = None,
    avs_electronic_account_balance_cents: int | None = None,
    reasonable_compatibility_bps: int = DEFAULT_REASONABLE_COMPATIBILITY_BPS,
    avs_proximity_buffer_cents: int = DEFAULT_AVS_PROXIMITY_BUFFER_CENTS,
    snap_certified_active: bool = False,
    tanf_certified_active: bool = False,
    language: NoticeLanguageMode = "en",
) -> ExParteRenewalReport:
    """
    Executes an individual-level 42 CFR sec. 435.916 MAGI and Non-MAGI ABD ex parte renewal
    sweep across all household members, applying asymmetric reasonable compatibility (42 CFR
    sec. 435.952(c)), AVS proximity checks, P.L. 119-21 6-month vs 12-month renewal rules,
    Z3 Open-World Unknown pruning, and Grade-6 bilingual continuation / gap communications.
    """
    if not members:
        raise ValueError("At least one household member is required for ex parte renewal.")

    chain = repo.jurisdiction_chain(case.jurisdiction)
    state_jur = next(
        (c for c in chain if c not in {"us", "phl", "nyc", "chi", "cook"}),
        case.jurisdiction,
    )
    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}
    magi_ids = list(units.magi_member_ids) or [m.person_id for m in members]
    unborn_extra = sum(max(1, m.expected_babies_count) for m in members if m.is_pregnant)
    base_magi_size = max(1, len(magi_ids))
    pregnant_magi_size = base_magi_size + unborn_extra

    params = _resolve_params(
        repo,
        state_jur,
        case.as_of_date,
        [
            ("medicaid_annual_renewal_months", "default"),
            ("medicaid_postpartum_months", "default"),
            ("medicaid_child_0_1_magi_bps", "default"),
            ("medicaid_child_1_5_magi_bps", "default"),
            ("medicaid_child_6_18_magi_bps", "default"),
            ("chip_child_magi_limit_bps", "default"),
            ("medicaid_pregnant_magi_bps", "default"),
            ("medicaid_adult_magi_limit_bps", "default"),
            ("ssi_fbr_monthly_cents", "individual"),
            ("ssi_fbr_monthly_cents", "couple"),
            ("ssi_ssp_monthly_cents", "individual"),
            ("ssi_resource_limit_cents", "individual"),
            ("ssi_resource_limit_cents", "couple"),
            ("msp_qmb_fpl_bps", "default"),
            ("msp_slmb_fpl_bps", "default"),
            ("msp_asset_limit_waived", "default"),
            ("doc_medicaid_reasonable_compatibility_enabled", "default"),
        ],
    )

    std_ren_mos = (
        params[("medicaid_annual_renewal_months", "default")].value_int
        if ("medicaid_annual_renewal_months", "default") in params
        else 12
    )
    pp_mos = (
        params[("medicaid_postpartum_months", "default")].value_int
        if ("medicaid_postpartum_months", "default") in params
        else 12
    )
    rc_enabled = (
        params[("doc_medicaid_reasonable_compatibility_enabled", "default")].value_int == 1
        if ("doc_medicaid_reasonable_compatibility_enabled", "default") in params
        else True
    )
    eff_rc_bps = max(0, reasonable_compatibility_bps) if rc_enabled else 0

    # Aggregate attested MAGI household monthly income (preserving None if all wage facts are unknown)
    any_income_known = any(
        by_id[pid].monthly_wages_cents is not None
        or by_id[pid].monthly_unearned_income_cents is not None
        for pid in magi_ids
    )
    attested_magi_monthly: int | None = (
        sum(
            (by_id[pid].monthly_wages_cents or 0) + (by_id[pid].monthly_unearned_income_cents or 0)
            for pid in magi_ids
        )
        if any_income_known
        else None
    )

    # Derive electronic monthly income from explicit match, case match, 4Q UI lookback, or active SNAP/TANF file
    eff_elec_monthly: int | None = (
        electronic_monthly_income_cents
        if electronic_monthly_income_cents is not None
        else case.electronic_wage_match_monthly_cents
    )
    data_sources_common: list[str] = []
    if eff_elec_monthly is not None:
        data_sources_common.append("state_quarterly_wage_and_fdsh_match")
    else:
        q4_sum = sum((by_id[pid].base_period_q4_wages_cents or 0) for pid in magi_ids)
        if q4_sum > 0:
            eff_elec_monthly = q4_sum // 3
            data_sources_common.append("ui_quarterly_base_period_wage_record")
        elif (snap_certified_active or tanf_certified_active) and attested_magi_monthly is not None:
            eff_elec_monthly = attested_magi_monthly
            if snap_certified_active:
                data_sources_common.append("active_snap_verified_case_file")
            if tanf_certified_active:
                data_sources_common.append("active_tanf_verified_case_file")

    if snap_certified_active and "active_snap_verified_case_file" not in data_sources_common:
        data_sources_common.append("active_snap_verified_case_file")
    if tanf_certified_active and "active_tanf_verified_case_file" not in data_sources_common:
        data_sources_common.append("active_tanf_verified_case_file")

    # Run Z3 Open-World Unknown pruning once for Medicaid so missing-fact forms ask only relevant unknowns
    try:
        z3_med_prune = prune_household_program_unknowns(repo, "Medicaid", members, case)
        z3_med_unknowns = list(z3_med_prune.relevant_unknowns)
    except ValueError:
        z3_med_unknowns = ["wages_cents"]

    has_dep_child = any(m.age is not None and m.age < 19 for m in members)
    adult_count = sum(1 for m in members if m.age is None or m.age >= 19)
    fpl_base = _resolve_fpl_monthly(repo, state_jur, case.as_of_date, base_magi_size)
    fpl_preg = _resolve_fpl_monthly(repo, state_jur, case.as_of_date, pregnant_magi_size)
    five_pct_disregard_base = (fpl_base * 500) // 10_000
    five_pct_disregard_preg = (fpl_preg * 500) // 10_000

    # Compile Non-MAGI ABD countable resources (SSI / MSP rules)
    is_couple = any(m.spouse_id is not None for m in members)
    ssi_res_ledger = compile_program_countable_resources(
        repo,
        "SSI",
        case.jurisdiction,
        case.as_of_date,
        members,
        vehicles=case.vehicles,
        financial_accounts=case.financial_accounts,
        explicit_countable_resources_cents=(
            avs_electronic_account_balance_cents
            if avs_electronic_account_balance_cents is not None
            else case.countable_resources_cents
        ),
        federal_tax_refund_cents=case.federal_tax_refund_cents,
        months_since_tax_refund_receipt=case.months_since_tax_refund_receipt,
        is_couple=is_couple,
    )
    ssi_res_limit = (
        params[("ssi_resource_limit_cents", "couple" if is_couple else "individual")].value_int
        if ("ssi_resource_limit_cents", "couple" if is_couple else "individual") in params
        else (300_000 if is_couple else 200_000)
    )
    msp_asset_waived = (
        params[("msp_asset_limit_waived", "default")].value_int == 1
        if ("msp_asset_limit_waived", "default") in params
        else False
    )

    member_outcomes: list[MemberExParteOutcome] = []
    magi_auto_cnt = 0
    abd_auto_cnt = 0
    chip_trans_cnt = 0
    rc_applied_cnt = 0
    gap_form_cnt = 0
    mkt_transfer_cnt = 0

    for m in members:
        m_age = m.age if m.age is not None else 30
        m_sources = list(data_sources_common)

        # 1. Continuous Postpartum Protection (42 U.S.C. sec. 1396a(e)(16))
        if (
            m.months_postpartum is not None
            and m.was_enrolled_in_medicaid_during_pregnancy
            and m.months_postpartum < pp_mos
        ):
            rem_pp = max(1, pp_mos - m.months_postpartum)
            magi_auto_cnt += 1
            member_outcomes.append(
                MemberExParteOutcome(
                    person_id=m.person_id,
                    pathway="CONTINUOUS_POSTPARTUM_PROTECTED",
                    disposition="EX_PARTE_AUTO_RENEWED",
                    renewal_cadence_months=pp_mos,
                    next_renewal_date=_add_calendar_months(case.as_of_date, rem_pp),
                    statutory_income_limit_monthly_cents=0,
                    attested_monthly_income_cents=attested_magi_monthly,
                    electronic_monthly_income_cents=eff_elec_monthly,
                    reasonable_compatibility_status="NOT_NEEDED_BOTH_WITHIN_LIMIT",
                    data_sources_used=[*m_sources, "medicaid_pregnancy_enrollment_ledger"],
                    citation="42 U.S.C. sec. 1396a(e)(16) & 42 CFR sec. 435.916(a)(2)",
                )
            )
            continue

        # 2. Non-MAGI Aged (65+), Blind, or Permanently/Totally Disabled (42 CFR sec. 435.916(b))
        is_abd = (
            m_age >= 65
            or m.is_permanently_totally_disabled
            or m.is_elderly_or_disabled
        )
        if is_abd and not m.is_pregnant and m_age >= 19:
            fbr_cents = (
                params[("ssi_fbr_monthly_cents", "couple" if is_couple else "individual")].value_int
                if ("ssi_fbr_monthly_cents", "couple" if is_couple else "individual") in params
                else 96_700
            )
            ssp_cents = (
                params[("ssi_ssp_monthly_cents", "individual")].value_int
                if ("ssi_ssp_monthly_cents", "individual") in params
                else 0
            )
            slmb_bps = (
                params[("msp_slmb_fpl_bps", "default")].value_int
                if ("msp_slmb_fpl_bps", "default") in params
                else 12_000
            )
            fpl_1p = _resolve_fpl_monthly(repo, state_jur, case.as_of_date, 2 if is_couple else 1)
            abd_inc_ceiling = max(fbr_cents + ssp_cents + 2_000, (fpl_1p * slmb_bps) // 10_000)

            indiv_att_inc = (
                (m.monthly_wages_cents or 0) + (m.monthly_unearned_income_cents or 0)
                if (m.monthly_wages_cents is not None or m.monthly_unearned_income_cents is not None)
                else None
            )
            indiv_elec_inc = (
                eff_elec_monthly
                if eff_elec_monthly is not None
                else (indiv_att_inc if m.unearned_is_ss_or_pension_exempt_from_pa_sp else None)
            )
            if m.unearned_is_ss_or_pension_exempt_from_pa_sp:
                m_sources.append("ssa_sdx_bende_cola_feed")

            verified_res: int | None = (
                avs_electronic_account_balance_cents
                if avs_electronic_account_balance_cents is not None
                else (
                    ssi_res_ledger.countable_resources_cents
                    if (case.financial_accounts or case.vehicles or case.countable_resources_cents is not None)
                    else None
                )
            )
            if avs_electronic_account_balance_cents is not None or case.financial_accounts:
                m_sources.append("electronic_asset_verification_system_avs")

            eff_res_limit = 100_000_000 if msp_asset_waived else ssi_res_limit
            safe_avs_ceiling = max(0, eff_res_limit - max(0, avs_proximity_buffer_cents))
            avs_safe = (
                True
                if msp_asset_waived
                else (verified_res is not None and verified_res <= safe_avs_ceiling)
            )

            best_abd_inc = indiv_elec_inc if indiv_elec_inc is not None else indiv_att_inc
            ssi_categorical = (
                best_abd_inc is not None
                and (m.monthly_wages_cents or 0) == 0
                and best_abd_inc <= (fbr_cents + ssp_cents + 2_000)
                and avs_safe
            )

            if best_abd_inc is not None and best_abd_inc <= abd_inc_ceiling and avs_safe:
                abd_auto_cnt += 1
                member_outcomes.append(
                    MemberExParteOutcome(
                        person_id=m.person_id,
                        pathway=(
                            "NON_MAGI_ABD_SSI_CATEGORICAL"
                            if ssi_categorical
                            else "NON_MAGI_ABD_INCOME_AND_AVS"
                        ),
                        disposition="EX_PARTE_AUTO_RENEWED",
                        renewal_cadence_months=std_ren_mos,
                        next_renewal_date=_add_calendar_months(case.as_of_date, std_ren_mos),
                        statutory_income_limit_monthly_cents=abd_inc_ceiling,
                        attested_monthly_income_cents=indiv_att_inc,
                        electronic_monthly_income_cents=indiv_elec_inc,
                        reasonable_compatibility_status="NOT_NEEDED_BOTH_WITHIN_LIMIT",
                        non_magi_resource_limit_cents=None if msp_asset_waived else ssi_res_limit,
                        non_magi_verified_resources_cents=verified_res,
                        avs_within_safe_margin=True,
                        data_sources_used=m_sources or ["ssa_sdx_and_avs_match"],
                        citation="42 CFR sec. 435.916(b) & 20 CFR sec. 416.1205",
                    )
                )
            else:
                gap_form_cnt += 1
                abd_gaps: list[str] = []
                prompt: str | None = None
                if best_abd_inc is None:
                    abd_gaps.append("monthly_unearned_income_cents")
                elif best_abd_inc > abd_inc_ceiling:
                    abd_gaps.append("medical_spenddown_or_income_proof")
                    prompt = (
                        f"Electronic/reported monthly income ({_fmt_dollars(best_abd_inc)}) exceeds the "
                        f"Non-MAGI ABD threshold ({_fmt_dollars(abd_inc_ceiling)}); verify medical expenses or trust exclusions."
                    )
                if not msp_asset_waived:
                    if verified_res is None:
                        abd_gaps.append("financial_account_balance_cents")
                    elif verified_res > ssi_res_limit:
                        abd_gaps.append("countable_resources_exclusion_proof")
                        prompt = (
                            f"AVS countable balance ({_fmt_dollars(verified_res)}) exceeds the "
                            f"{_fmt_dollars(ssi_res_limit)} Non-MAGI limit; confirm burial, ABLE, or tax-refund exclusions."
                        )
                    elif verified_res > safe_avs_ceiling:
                        abd_gaps.append("current_bank_statement_near_limit")
                        prompt = (
                            f"AVS balance ({_fmt_dollars(verified_res)}) is within {_fmt_dollars(avs_proximity_buffer_cents)} "
                            f"of the {_fmt_dollars(ssi_res_limit)} limit; confirm current statement balance."
                        )
                member_outcomes.append(
                    MemberExParteOutcome(
                        person_id=m.person_id,
                        pathway="NON_MAGI_ABD_INCOME_AND_AVS",
                        disposition="PRE_POPULATED_RENEWAL_FORM_REQUIRED",
                        renewal_cadence_months=std_ren_mos,
                        next_renewal_date=_add_calendar_months(case.as_of_date, std_ren_mos),
                        statutory_income_limit_monthly_cents=abd_inc_ceiling,
                        attested_monthly_income_cents=indiv_att_inc,
                        electronic_monthly_income_cents=indiv_elec_inc,
                        reasonable_compatibility_status=(
                            "MISSING_INCOME_DATA"
                            if best_abd_inc is None
                            else "DISCREPANCY_EXCEEDS_THRESHOLD_TIER2"
                        ),
                        non_magi_resource_limit_cents=None if msp_asset_waived else ssi_res_limit,
                        non_magi_verified_resources_cents=verified_res,
                        avs_within_safe_margin=avs_safe,
                        data_sources_used=m_sources,
                        requested_gap_fields=abd_gaps,
                        tier2_clarification_prompt=prompt,
                        citation="42 CFR sec. 435.916(b)",
                    )
                )
            continue

        # 3. Individual-Level MAGI Pathways (Child, Pregnant, Parent/Caretaker, Expansion Adult)
        chip_limit_cents = 0
        obbba_subj = False
        obbba_met: bool | None = None
        cadence_mos = std_ren_mos

        if m.is_pregnant:
            pathway: ExPartePathway = "MAGI_PREGNANT"
            preg_bps = (
                params[("medicaid_pregnant_magi_bps", "default")].value_int
                if ("medicaid_pregnant_magi_bps", "default") in params
                else 20_000
            )
            limit_cents = ((fpl_preg * preg_bps) // 10_000) + five_pct_disregard_preg
            cite = "42 CFR secs. 435.116 & 435.916(a)(2)"
        elif m_age < 19:
            pathway = "MAGI_CHILD"
            if m_age < 1:
                c_key = ("medicaid_child_0_1_magi_bps", "default")
            elif m_age <= 5:
                c_key = ("medicaid_child_1_5_magi_bps", "default")
            else:
                c_key = ("medicaid_child_6_18_magi_bps", "default")
            c_bps = params[c_key].value_int if c_key in params else 13_800
            limit_cents = ((fpl_base * c_bps) // 10_000) + five_pct_disregard_base
            chip_rec = resolve_chip_child_limit(
                repo, state_jur, case.as_of_date, m_age, case.as_of_recorded,
                county_fips=case.county_fips,
            )
            chip_bps = chip_rec.value_int if chip_rec is not None else 25_000
            chip_limit_cents = ((fpl_base * chip_bps) // 10_000) + five_pct_disregard_base
            cite = "42 CFR secs. 435.118 & 435.916(a)(2)"
        else:
            ceil_c, dis_c, cat_active, adult_cite, _ = resolve_effective_adult_medicaid_ceiling_cents(
                repo,
                state_jur,
                case.as_of_date,
                base_magi_size,
                adult_count=adult_count,
                has_dependent_child=has_dep_child,
                has_pregnant_member=False,
            )
            adult_exp_bps = (
                params[("medicaid_adult_magi_limit_bps", "default")].value_int
                if ("medicaid_adult_magi_limit_bps", "default") in params
                else 0
            )
            if cat_active == 0 or ceil_c <= 0:
                pathway = "NON_EXPANSION_ADULT_COVERAGE_GAP"
                limit_cents = 0
                cite = adult_cite
            elif adult_exp_bps == 0 and has_dep_child:
                pathway = "MAGI_PARENT_CARETAKER"
                limit_cents = ceil_c + dis_c
                cite = f"{adult_cite} & 42 CFR sec. 435.916(a)(2)"
            else:
                pathway = (
                    "MAGI_PARENT_CARETAKER"
                    if (has_dep_child and not is_person_subject_to_obbba_medicaid_6_month_rules(
                        m, members, state_jur=state_jur, as_of_date=case.as_of_date
                    ))
                    else "MAGI_EXPANSION_ADULT"
                )
                limit_cents = ceil_c + dis_c
                obbba_subj = is_person_subject_to_obbba_medicaid_6_month_rules(
                    m,
                    members,
                    state_jur=state_jur,
                    as_of_date=case.as_of_date,
                )
                if obbba_subj:
                    cadence_mos = 6
                    obbba_met = person_meets_obbba_community_engagement(
                        m,
                        electronic_monthly_wages_cents=eff_elec_monthly,
                    )
                    cite = "42 U.S.C. sec. 1396a(e)(14)(L) (P.L. 119-21 secs. 71107 & 71119) & 42 CFR sec. 435.916(a)(2)"
                else:
                    cite = f"{adult_cite} & 42 CFR sec. 435.916(a)(2)"

        next_dt = _add_calendar_months(case.as_of_date, cadence_mos)

        if pathway == "NON_EXPANSION_ADULT_COVERAGE_GAP":
            mkt_transfer_cnt += 1
            member_outcomes.append(
                MemberExParteOutcome(
                    person_id=m.person_id,
                    pathway=pathway,
                    disposition="ACA_MARKETPLACE_ACCOUNT_TRANSFER",
                    renewal_cadence_months=cadence_mos,
                    next_renewal_date=next_dt,
                    statutory_income_limit_monthly_cents=0,
                    attested_monthly_income_cents=attested_magi_monthly,
                    electronic_monthly_income_cents=eff_elec_monthly,
                    reasonable_compatibility_status="ASYMMETRIC_ATTESTED_OVER_LIMIT",
                    data_sources_used=m_sources,
                    requested_gap_fields=["disability_or_pregnancy_screening_before_termination"],
                    tier2_clarification_prompt=(
                        f"{state_jur.upper()} has not adopted Adult VIII Medicaid expansion; "
                        "screen for disability, pregnancy, or caretaker status before Marketplace transfer."
                    ),
                    citation="42 CFR secs. 435.916(f)(1) & 435.1200",
                )
            )
            continue

        # Evaluate income & asymmetric reasonable compatibility
        if attested_magi_monthly is None and eff_elec_monthly is None:
            gap_form_cnt += 1
            member_outcomes.append(
                MemberExParteOutcome(
                    person_id=m.person_id,
                    pathway=pathway,
                    disposition="PRE_POPULATED_RENEWAL_FORM_REQUIRED",
                    renewal_cadence_months=cadence_mos,
                    next_renewal_date=next_dt,
                    statutory_income_limit_monthly_cents=limit_cents,
                    attested_monthly_income_cents=None,
                    electronic_monthly_income_cents=None,
                    reasonable_compatibility_status="MISSING_INCOME_DATA",
                    obbba_6_month_subject=obbba_subj,
                    obbba_community_engagement_met_ex_parte=obbba_met,
                    data_sources_used=m_sources,
                    requested_gap_fields=z3_med_unknowns or ["wages_cents"],
                    tier2_clarification_prompt=(
                        "No active electronic wage or SNAP/TANF income match on file; confirm current monthly pay."
                    ),
                    citation="42 CFR sec. 435.916(a)(3)",
                )
            )
            continue

        rc_status: ReasonableCompatibilityOutcome
        disc_bps: int | None = None
        inc_passes_medicaid = False
        tier2_prompt: str | None = None

        if attested_magi_monthly is None and eff_elec_monthly is not None:
            if eff_elec_monthly <= limit_cents:
                inc_passes_medicaid = True
                rc_status = "ELECTRONIC_ONLY_VERIFIED_WITHIN_LIMIT"
            else:
                rc_status = "DISCREPANCY_EXCEEDS_THRESHOLD_TIER2"
                tier2_prompt = (
                    f"Electronic wage data shows {_fmt_dollars(eff_elec_monthly)}/mo, above the "
                    f"{_fmt_dollars(limit_cents)}/mo {pathway} limit; confirm current monthly pay on pre-filled form."
                )
        elif attested_magi_monthly is not None and eff_elec_monthly is None:
            if attested_magi_monthly <= limit_cents and (snap_certified_active or tanf_certified_active):
                inc_passes_medicaid = True
                rc_status = "NOT_NEEDED_BOTH_WITHIN_LIMIT"
            elif attested_magi_monthly <= limit_cents:
                rc_status = "MISSING_INCOME_DATA"
                tier2_prompt = (
                    f"Self-attested income ({_fmt_dollars(attested_magi_monthly)}/mo) is within the "
                    f"{_fmt_dollars(limit_cents)}/mo limit, but no electronic match returned; confirm recent pay proof."
                )
            else:
                rc_status = "ASYMMETRIC_ATTESTED_OVER_LIMIT"
        else:
            assert attested_magi_monthly is not None and eff_elec_monthly is not None
            if attested_magi_monthly <= limit_cents and eff_elec_monthly <= limit_cents:
                inc_passes_medicaid = True
                rc_status = "NOT_NEEDED_BOTH_WITHIN_LIMIT"
            elif attested_magi_monthly > limit_cents:
                # Asymmetric rule: client attested over limit; do not use reasonable compatibility to override
                rc_status = "ASYMMETRIC_ATTESTED_OVER_LIMIT"
            else:
                # Attested <= limit, Electronic > limit -> test Reasonable Compatibility
                diff_c = eff_elec_monthly - attested_magi_monthly
                if attested_magi_monthly > 0:
                    disc_bps = (diff_c * 10_000) // attested_magi_monthly
                    within_rc = (diff_c * 10_000) <= (attested_magi_monthly * eff_rc_bps)
                else:
                    disc_bps = 10_000 if diff_c > 0 else 0
                    within_rc = False
                if within_rc:
                    inc_passes_medicaid = True
                    rc_status = "REASONABLE_COMPATIBILITY_ACCEPTED"
                    rc_applied_cnt += 1
                else:
                    rc_status = "DISCREPANCY_EXCEEDS_THRESHOLD_TIER2"
                    tier2_prompt = (
                        f"You reported monthly income of {_fmt_dollars(attested_magi_monthly)}, while electronic "
                        f"wage records show {_fmt_dollars(eff_elec_monthly)} (outside the {eff_rc_bps / 100:.0f}% "
                        "reasonable compatibility threshold). Please upload a recent pay stub or explain the change."
                    )

        if inc_passes_medicaid:
            if obbba_subj and obbba_met is False:
                gap_form_cnt += 1
                member_outcomes.append(
                    MemberExParteOutcome(
                        person_id=m.person_id,
                        pathway=pathway,
                        disposition="PRE_POPULATED_RENEWAL_FORM_REQUIRED",
                        renewal_cadence_months=cadence_mos,
                        next_renewal_date=next_dt,
                        statutory_income_limit_monthly_cents=limit_cents,
                        attested_monthly_income_cents=attested_magi_monthly,
                        electronic_monthly_income_cents=eff_elec_monthly,
                        reasonable_compatibility_status=rc_status,
                        discrepancy_bps=disc_bps,
                        obbba_6_month_subject=True,
                        obbba_community_engagement_met_ex_parte=False,
                        data_sources_used=m_sources,
                        requested_gap_fields=["monthly_work_or_training_hours_or_exemption"],
                        tier2_clarification_prompt=(
                            f"Income qualifies, but electronic wage records are below "
                            f"{_fmt_dollars(OBBBA_FLSA_MONTHLY_WAGE_EQUIVALENT_CENTS)}/mo (80 hours at FLSA minimum wage); "
                            "confirm 80 monthly work/program hours or an exemption within 30 days."
                        ),
                        citation=cite,
                    )
                )
            else:
                magi_auto_cnt += 1
                member_outcomes.append(
                    MemberExParteOutcome(
                        person_id=m.person_id,
                        pathway=pathway,
                        disposition="EX_PARTE_AUTO_RENEWED",
                        renewal_cadence_months=cadence_mos,
                        next_renewal_date=next_dt,
                        statutory_income_limit_monthly_cents=limit_cents,
                        attested_monthly_income_cents=attested_magi_monthly,
                        electronic_monthly_income_cents=eff_elec_monthly,
                        reasonable_compatibility_status=rc_status,
                        discrepancy_bps=disc_bps,
                        obbba_6_month_subject=obbba_subj,
                        obbba_community_engagement_met_ex_parte=obbba_met,
                        data_sources_used=m_sources or ["electronic_ex_parte_verification"],
                        citation=cite,
                    )
                )
            continue

        # Check Title XXI CHIP automatic seamless transition for children < 19 above Medicaid floor
        best_child_inc = eff_elec_monthly if eff_elec_monthly is not None else attested_magi_monthly
        if (
            pathway == "MAGI_CHILD"
            and best_child_inc is not None
            and best_child_inc <= chip_limit_cents
            and (attested_magi_monthly is None or attested_magi_monthly <= chip_limit_cents)
        ):
            chip_trans_cnt += 1
            member_outcomes.append(
                MemberExParteOutcome(
                    person_id=m.person_id,
                    pathway="MAGI_CHILD",
                    disposition="CHIP_CONTINUITY_AUTO_TRANSITION",
                    renewal_cadence_months=12,
                    next_renewal_date=_add_calendar_months(case.as_of_date, 12),
                    statutory_income_limit_monthly_cents=chip_limit_cents,
                    attested_monthly_income_cents=attested_magi_monthly,
                    electronic_monthly_income_cents=eff_elec_monthly,
                    reasonable_compatibility_status="NOT_NEEDED_BOTH_WITHIN_LIMIT",
                    data_sources_used=m_sources or ["electronic_ex_parte_verification"],
                    citation="42 CFR secs. 435.916(f)(1) & 457.340",
                )
            )
            continue

        if rc_status == "ASYMMETRIC_ATTESTED_OVER_LIMIT":
            mkt_transfer_cnt += 1
            member_outcomes.append(
                MemberExParteOutcome(
                    person_id=m.person_id,
                    pathway=pathway,
                    disposition="ACA_MARKETPLACE_ACCOUNT_TRANSFER",
                    renewal_cadence_months=cadence_mos,
                    next_renewal_date=next_dt,
                    statutory_income_limit_monthly_cents=limit_cents,
                    attested_monthly_income_cents=attested_magi_monthly,
                    electronic_monthly_income_cents=eff_elec_monthly,
                    reasonable_compatibility_status=rc_status,
                    data_sources_used=m_sources,
                    requested_gap_fields=["confirm_income_before_marketplace_transfer"],
                    tier2_clarification_prompt=(
                        f"Self-attested monthly income ({_fmt_dollars(attested_magi_monthly or 0)}) exceeds the "
                        f"{_fmt_dollars(limit_cents)} Medicaid limit; transferring account to ACA Marketplace after screening all bases."
                    ),
                    citation="42 CFR secs. 435.916(f) & 435.1200",
                )
            )
        else:
            gap_form_cnt += 1
            member_outcomes.append(
                MemberExParteOutcome(
                    person_id=m.person_id,
                    pathway=pathway,
                    disposition="PRE_POPULATED_RENEWAL_FORM_REQUIRED",
                    renewal_cadence_months=cadence_mos,
                    next_renewal_date=next_dt,
                    statutory_income_limit_monthly_cents=limit_cents,
                    attested_monthly_income_cents=attested_magi_monthly,
                    electronic_monthly_income_cents=eff_elec_monthly,
                    reasonable_compatibility_status=rc_status,
                    discrepancy_bps=disc_bps,
                    obbba_6_month_subject=obbba_subj,
                    obbba_community_engagement_met_ex_parte=obbba_met,
                    data_sources_used=m_sources,
                    requested_gap_fields=z3_med_unknowns or ["wages_cents"],
                    tier2_clarification_prompt=tier2_prompt,
                    citation="42 CFR sec. 435.916(a)(3) & 42 CFR sec. 435.952(c)",
                )
            )

    renewed_list = [
        o
        for o in member_outcomes
        if o.disposition in ("EX_PARTE_AUTO_RENEWED", "CHIP_CONTINUITY_AUTO_TRANSITION")
    ]
    pending_list = [
        o
        for o in member_outcomes
        if o.disposition in ("PRE_POPULATED_RENEWAL_FORM_REQUIRED", "ACA_MARKETPLACE_ACCOUNT_TRANSFER")
    ]

    total_eval = len(member_outcomes)
    total_auto = magi_auto_cnt + abd_auto_cnt + chip_trans_cnt
    rate_bps = (total_auto * 10_000) // total_eval

    if total_auto == total_eval:
        hh_disp: Literal[
            "ALL_MEMBERS_AUTO_RENEWED_NO_ACTION",
            "SPLIT_HOUSEHOLD_PARTIAL_AUTO_RENEWED_AND_GAP_FORM",
            "PRE_POPULATED_GAP_FORM_OR_TRANSFER_REQUIRED",
        ] = "ALL_MEMBERS_AUTO_RENEWED_NO_ACTION"
    elif total_auto > 0:
        hh_disp = "SPLIT_HOUSEHOLD_PARTIAL_AUTO_RENEWED_AND_GAP_FORM"
    else:
        hh_disp = "PRE_POPULATED_GAP_FORM_OR_TRANSFER_REQUIRED"

    verified_inc_for_notice = (
        eff_elec_monthly
        if eff_elec_monthly is not None
        else (attested_magi_monthly or 0)
    )
    no_action_doc = (
        _build_no_action_notice(
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            renewed_outcomes=renewed_list,
            verified_monthly_income_cents=verified_inc_for_notice,
            language=language,
        )
        if renewed_list
        else None
    )
    prefilled_facts = {
        "jurisdiction": case.jurisdiction,
        "as_of_date": case.as_of_date.isoformat(),
        "household_size": len(members),
        "attested_monthly_income_cents": attested_magi_monthly,
        "electronic_monthly_income_cents": eff_elec_monthly,
        "auto_renewed_person_ids": [o.person_id for o in renewed_list],
    }
    gap_doc = (
        _build_pre_populated_gap_packet(
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            pending_outcomes=pending_list,
            auto_renewed_ids=[o.person_id for o in renewed_list],
            prefilled_facts=prefilled_facts,
            language=language,
        )
        if pending_list
        else None
    )

    can_align = bool(snap_certified_active or tanf_certified_active) and total_auto > 0
    align_note = (
        "Active SNAP/TANF verified income used for Medicaid ex parte renewal; renewal clock can align with SNAP/TANF cycle."
        if can_align
        else "Run joint SNAP/TANF screening on renewal packet to synchronize certification clocks and cut duplicate wage checks."
    )

    return ExParteRenewalReport(
        jurisdiction=case.jurisdiction,
        state_jurisdiction=state_jur,
        as_of_date=case.as_of_date,
        reasonable_compatibility_bps=eff_rc_bps,
        avs_proximity_buffer_cents=avs_proximity_buffer_cents,
        household_disposition=hh_disp,
        member_outcomes=member_outcomes,
        no_action_notice=no_action_doc,
        pre_populated_gap_packet=gap_doc,
        cross_program_alignment=CrossProgramRenewalAlignment(
            snap_corroboration_used=snap_certified_active,
            tanf_corroboration_used=tanf_certified_active,
            can_align_snap_and_medicaid_clock=can_align,
            alignment_note=align_note,
        ),
        funnel_metrics=ExParteFunnelMetrics(
            total_members_evaluated=total_eval,
            ex_parte_auto_renewed_count=total_auto,
            magi_auto_renewed_count=magi_auto_cnt,
            non_magi_abd_auto_renewed_count=abd_auto_cnt,
            chip_auto_transition_count=chip_trans_cnt,
            reasonable_compatibility_applied_count=rc_applied_cnt,
            pre_populated_form_required_count=gap_form_cnt,
            marketplace_account_transfer_count=mkt_transfer_cnt,
            member_ex_parte_rate_bps=rate_bps,
            estimated_caseworker_minutes_saved=total_auto * DEFAULT_MINUTES_SAVED_PER_EX_PARTE_MEMBER,
        ),
    )


__all__ = [
    "AUTHORIZATION_BOUNDARY_NOTICE",
    "CrossProgramRenewalAlignment",
    "DEFAULT_AVS_PROXIMITY_BUFFER_CENTS",
    "DEFAULT_MINUTES_SAVED_PER_EX_PARTE_MEMBER",
    "DEFAULT_REASONABLE_COMPATIBILITY_BPS",
    "ExParteCommunicationArtifact",
    "ExParteDisposition",
    "ExParteFunnelMetrics",
    "ExPartePathway",
    "ExParteRenewalReport",
    "MemberExParteOutcome",
    "ReasonableCompatibilityOutcome",
    "_add_calendar_months",
    "_build_no_action_notice",
    "_build_pre_populated_gap_packet",
    "_fmt_dollars",
    "_resolve_fpl_monthly",
    "_resolve_params",
    "evaluate_ex_parte_renewal",
]
