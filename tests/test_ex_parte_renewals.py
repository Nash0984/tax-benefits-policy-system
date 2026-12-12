from __future__ import annotations

from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.rules.change_reporting import evaluate_certification_lifecycle_and_reporting
from policy_system.rules.evaluator import DwellingAndCaseFacts
from policy_system.rules.ex_parte_renewals import evaluate_ex_parte_renewal
from policy_system.rules.household_units import PersonFact

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_SQL_PATH = REPO_ROOT / "migrations" / "002_seed_programs.sql"


def test_texas_individual_level_split_household_and_chip_continuity() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    tx_parent = PersonFact(
        person_id="tx_parent",
        age=33,
        is_primary_applicant=True,
        monthly_wages_cents=220_000,
        monthly_unearned_income_cents=0,
    )
    tx_child = PersonFact(
        person_id="tx_child",
        age=7,
        claimed_as_dependent_by="tx_parent",
        monthly_wages_cents=0,
        monthly_unearned_income_cents=0,
    )
    case = DwellingAndCaseFacts(jurisdiction="tx", as_of_date=date(2027, 2, 1))

    rep = evaluate_ex_parte_renewal(
        repo,
        [tx_parent, tx_child],
        case,
        electronic_monthly_income_cents=220_000,
        language="bilingual",
    )
    assert rep.household_disposition == "SPLIT_HOUSEHOLD_PARTIAL_AUTO_RENEWED_AND_GAP_FORM"
    by_pid = {o.person_id: o for o in rep.member_outcomes}
    assert by_pid["tx_child"].pathway == "MAGI_CHILD"
    assert by_pid["tx_child"].disposition == "EX_PARTE_AUTO_RENEWED"
    assert by_pid["tx_child"].renewal_cadence_months == 12
    assert by_pid["tx_parent"].pathway == "MAGI_PARENT_CARETAKER"
    assert by_pid["tx_parent"].disposition == "ACA_MARKETPLACE_ACCOUNT_TRANSFER"

    assert rep.no_action_notice is not None
    assert rep.no_action_notice.covered_person_ids == ["tx_child"]
    assert rep.no_action_notice.english_lint_report.passed is True
    assert rep.no_action_notice.english_lint_report.flesch_kincaid_grade <= 6.0
    assert rep.no_action_notice.spanish_lint_report is not None
    assert rep.no_action_notice.spanish_lint_report.passed is True
    assert (rep.no_action_notice.spanish_lint_report.fernandez_huerta_score or 0.0) >= 60.0

    assert rep.pre_populated_gap_packet is not None
    assert rep.pre_populated_gap_packet.english_lint_report.passed is True
    assert rep.pre_populated_gap_packet.english_lint_report.flesch_kincaid_grade <= 6.0
    assert rep.pre_populated_gap_packet.spanish_lint_report is not None
    assert rep.pre_populated_gap_packet.spanish_lint_report.passed is True
    assert (rep.pre_populated_gap_packet.spanish_lint_report.fernandez_huerta_score or 0.0) >= 60.0

    # At $3,200/mo in TX (2-person home), child is above Medicaid child floor (~138% FPL) but within CHIP (~201%+5% FPL)
    tx_parent_higher = PersonFact(
        person_id="tx_parent",
        age=33,
        is_primary_applicant=True,
        monthly_wages_cents=320_000,
        monthly_unearned_income_cents=0,
    )
    rep_chip = evaluate_ex_parte_renewal(
        repo,
        [tx_parent_higher, tx_child],
        case,
        electronic_monthly_income_cents=320_000,
    )
    by_pid_chip = {o.person_id: o for o in rep_chip.member_outcomes}
    assert by_pid_chip["tx_child"].disposition == "CHIP_CONTINUITY_AUTO_TRANSITION"
    assert rep_chip.funnel_metrics.chip_auto_transition_count == 1


def test_non_magi_abd_ex_parte_and_texas_avs_proximity_buffer() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    abd_senior = PersonFact(
        person_id="tx_senior",
        age=71,
        is_primary_applicant=True,
        is_elderly_or_disabled=True,
        monthly_wages_cents=0,
        monthly_unearned_income_cents=95_000,
        unearned_is_ss_or_pension_exempt_from_pa_sp=True,
    )
    case = DwellingAndCaseFacts(jurisdiction="tx", as_of_date=date(2027, 2, 1))

    # 1. AVS balance $1,500 <= ($2,000 limit - $300 proximity buffer = $1,700) -> auto-renewed ex parte
    safe_rep = evaluate_ex_parte_renewal(
        repo,
        [abd_senior],
        case,
        avs_electronic_account_balance_cents=150_000,
        avs_proximity_buffer_cents=30_000,
    )
    assert safe_rep.household_disposition == "ALL_MEMBERS_AUTO_RENEWED_NO_ACTION"
    out_safe = safe_rep.member_outcomes[0]
    assert out_safe.pathway == "NON_MAGI_ABD_SSI_CATEGORICAL"
    assert out_safe.disposition == "EX_PARTE_AUTO_RENEWED"
    assert out_safe.avs_within_safe_margin is True
    assert safe_rep.funnel_metrics.non_magi_abd_auto_renewed_count == 1
    assert safe_rep.pre_populated_gap_packet is None

    # 2. AVS balance $1,850 sits within $300 of the $2,000 ceiling -> targeted near-limit check
    near_rep = evaluate_ex_parte_renewal(
        repo,
        [abd_senior],
        case,
        avs_electronic_account_balance_cents=185_000,
        avs_proximity_buffer_cents=30_000,
    )
    out_near = near_rep.member_outcomes[0]
    assert out_near.disposition == "PRE_POPULATED_RENEWAL_FORM_REQUIRED"
    assert out_near.avs_within_safe_margin is False
    assert "current_bank_statement_near_limit" in out_near.requested_gap_fields


def test_asymmetric_reasonable_compatibility_10pct_20pct_and_over_limit() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    pa_adult = PersonFact(
        person_id="pa_adult",
        age=29,
        is_primary_applicant=True,
        monthly_wages_cents=175_000,
        monthly_unearned_income_cents=0,
    )
    # Pre-2027 baseline date so 12-month expansion check applies cleanly
    case = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 12, 8))

    # 1. Electronic match $1,900/mo vs attested $1,750/mo (+8.57% discrepancy) passes 10% (1000 bps)
    rc_pass = evaluate_ex_parte_renewal(
        repo,
        [pa_adult],
        case,
        electronic_monthly_income_cents=190_000,
        reasonable_compatibility_bps=1_000,
    )
    assert rc_pass.member_outcomes[0].disposition == "EX_PARTE_AUTO_RENEWED"
    assert rc_pass.member_outcomes[0].reasonable_compatibility_status == "REASONABLE_COMPATIBILITY_ACCEPTED"
    assert rc_pass.funnel_metrics.reasonable_compatibility_applied_count == 1

    # 2. Electronic match $2,050/mo vs attested $1,750/mo (+17.14% discrepancy) fails 10% -> Tier-2 gap form
    rc_tier2 = evaluate_ex_parte_renewal(
        repo,
        [pa_adult],
        case,
        electronic_monthly_income_cents=205_000,
        reasonable_compatibility_bps=1_000,
    )
    assert rc_tier2.member_outcomes[0].disposition == "PRE_POPULATED_RENEWAL_FORM_REQUIRED"
    assert rc_tier2.member_outcomes[0].reasonable_compatibility_status == "DISCREPANCY_EXCEEDS_THRESHOLD_TIER2"
    assert "$1,750.00" in (rc_tier2.member_outcomes[0].tier2_clarification_prompt or "")
    assert "$2,050.00" in (rc_tier2.member_outcomes[0].tier2_clarification_prompt or "")

    # 3. Raising threshold to 20% (2000 bps unwinding lever) auto-renews the +17.14% discrepancy
    rc_20pct = evaluate_ex_parte_renewal(
        repo,
        [pa_adult],
        case,
        electronic_monthly_income_cents=205_000,
        reasonable_compatibility_bps=2_000,
    )
    assert rc_20pct.member_outcomes[0].disposition == "EX_PARTE_AUTO_RENEWED"

    # 4. Asymmetric rule: client attests $2,500/mo (over limit) while electronic match is $1,500/mo (under limit)
    over_att_adult = PersonFact(
        person_id="pa_adult",
        age=29,
        is_primary_applicant=True,
        monthly_wages_cents=250_000,
        monthly_unearned_income_cents=0,
    )
    asym_rep = evaluate_ex_parte_renewal(
        repo,
        [over_att_adult],
        case,
        electronic_monthly_income_cents=150_000,
        reasonable_compatibility_bps=2_000,
    )
    assert asym_rep.member_outcomes[0].reasonable_compatibility_status == "ASYMMETRIC_ATTESTED_OVER_LIMIT"
    assert asym_rep.member_outcomes[0].disposition == "ACA_MARKETPLACE_ACCOUNT_TRANSFER"


def test_post_obbba_pl_119_21_6_month_vs_12_month_split_and_ex_parte_wage_equivalence() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)

    # 1. Childless PA expansion adult on 2027-02-01 earning $1,200/mo (>= $580 FLSA 80-hr wage equivalence)
    pa_worker = PersonFact(
        person_id="pa_exp_ok",
        age=36,
        is_primary_applicant=True,
        monthly_wages_cents=120_000,
        monthly_unearned_income_cents=0,
    )
    case_2027 = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2027, 2, 1))
    rep_ok = evaluate_ex_parte_renewal(
        repo,
        [pa_worker],
        case_2027,
        electronic_monthly_income_cents=120_000,
    )
    out_ok = rep_ok.member_outcomes[0]
    assert out_ok.obbba_6_month_subject is True
    assert out_ok.renewal_cadence_months == 6
    assert out_ok.next_renewal_date == date(2027, 8, 1)
    assert out_ok.obbba_community_engagement_met_ex_parte is True
    assert out_ok.disposition == "EX_PARTE_AUTO_RENEWED"

    # 2. Childless PA expansion adult on 2027-02-01 at $300/mo and 20 hrs/mo -> 30-day cure alert & pre-filled gap form
    pa_low_hrs = PersonFact(
        person_id="pa_exp_cure",
        age=36,
        is_primary_applicant=True,
        monthly_wages_cents=30_000,
        monthly_unearned_income_cents=0,
        monthly_work_or_training_hours=20,
    )
    rep_cure = evaluate_ex_parte_renewal(
        repo,
        [pa_low_hrs],
        case_2027,
        electronic_monthly_income_cents=30_000,
    )
    out_cure = rep_cure.member_outcomes[0]
    assert out_cure.obbba_6_month_subject is True
    assert out_cure.obbba_community_engagement_met_ex_parte is False
    assert out_cure.disposition == "PRE_POPULATED_RENEWAL_FORM_REQUIRED"

    lc_cure = evaluate_certification_lifecycle_and_reporting(repo, [pa_low_hrs], case_2027)
    med_clk = next(c for c in lc_cure.program_clocks if c.program == "Medicaid")
    assert med_clk.certification_period_months == 6
    assert med_clk.certification_track == "OBBBA_EXPANSION_6_MONTH_EX_PARTE_REDETERMINATION"
    assert any(a.alert_code == "MEDICAID_OBBBA_COMMUNITY_ENGAGEMENT_30_DAY_CURE" for a in lc_cure.alerts)

    # 3. Parent of 10-year-old child (< 14 exemption under P.L. 119-21) stays on 12-month renewal
    kid_10 = PersonFact(
        person_id="k10",
        age=10,
        claimed_as_dependent_by="pa_exp_cure",
        monthly_wages_cents=0,
        monthly_unearned_income_cents=0,
    )
    rep_parent_exempt = evaluate_ex_parte_renewal(
        repo,
        [pa_low_hrs, kid_10],
        case_2027,
        electronic_monthly_income_cents=30_000,
    )
    parent_out = next(o for o in rep_parent_exempt.member_outcomes if o.person_id == "pa_exp_cure")
    assert parent_out.obbba_6_month_subject is False
    assert parent_out.renewal_cadence_months == 12
    assert parent_out.disposition == "EX_PARTE_AUTO_RENEWED"

    # 4. Early-launch Montana adult on 2026-10-01 (>= 2026-07-01 MT launch) is already on 6-month cadence
    mt_case = DwellingAndCaseFacts(jurisdiction="mt", as_of_date=date(2026, 10, 1))
    rep_mt = evaluate_ex_parte_renewal(
        repo,
        [pa_worker],
        mt_case,
        electronic_monthly_income_cents=120_000,
    )
    assert rep_mt.member_outcomes[0].obbba_6_month_subject is True
    assert rep_mt.member_outcomes[0].renewal_cadence_months == 6


def test_cross_program_snap_corroboration_and_http_api_endpoint() -> None:
    repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
    svc = PolicyService(repo)
    app, _ = create_app_and_mcp(lambda: svc)
    client = TestClient(app)

    member = PersonFact(
        person_id="m_snap",
        age=28,
        is_primary_applicant=True,
        monthly_wages_cents=130_000,
        monthly_unearned_income_cents=0,
    )
    case = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2027, 2, 1))

    resp = client.post(
        "/api/v1/lifecycle/ex-parte-renewal",
        json={
            "members": [member.model_dump(mode="json")],
            "case": case.model_dump(mode="json"),
            "snap_certified_active": True,
            "language": "bilingual",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["household_disposition"] == "ALL_MEMBERS_AUTO_RENEWED_NO_ACTION"
    assert body["cross_program_alignment"]["snap_corroboration_used"] is True
    assert body["cross_program_alignment"]["can_align_snap_and_medicaid_clock"] is True
    assert body["funnel_metrics"]["member_ex_parte_rate_bps"] == 10_000
    assert body["funnel_metrics"]["estimated_caseworker_minutes_saved"] == 35
    assert body["requires_human_authorization"] is True
    assert "Calculation is not authorization" in body["authorization_notice"]
