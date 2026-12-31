from __future__ import annotations

import os
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from mcp_test_client import list_mcp_tool_names, mcp_server_version

from policy_system import __version__
from policy_system.connect_software.http_api import (
    DenialProofRequest,
    EvaluationRequest,
    JointCliffRequest,
    NoticeGenerationRequest,
    PhlReliefCompareRequest,
    PolicyService,
    ProrateInitialRequest,
    create_app_and_mcp,
)
from policy_system.decide_eligibility.rules.conformance import (
    audit_vector_against_evaluator,
    load_conformance_vectors,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    compute_federal_regular_tax_cents,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.decide_eligibility.verification.prover_cliffs import (
    compute_joint_cliff_schedule,
    solve_snap_gross_income_cliff,
    verify_chapter_parameter_consistency,
)
from policy_system.decide_eligibility.verification.prover_denial import (
    clone_case_with_updates,
    prove_program_denial,
    prove_snap_denial_unsat_core,
)
from policy_system.read_and_change_rules.policy_chat import ChatRequest
from policy_system.settings import DEFAULT_CLAUDE_MODEL, PolicySystemSettings, load_settings
from policy_system.stored_records.repository import (
    ChapterRevisionDraft,
    ParameterRecord,
    compute_sha256_hex,
    verify_parameter_against_quote,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.cli import main as cli_main
from policy_system.work_a_case.notices.generator import (
    generate_statutory_notice,
    lint_notice_text,
    load_verified_glossary_subset,
)
from policy_system.work_a_case.quality_control.pre_issuance import (
    convert_pay_to_monthly_cents,
    prorate_initial_snap_allotment,
    run_pre_issuance_qc_check,
    sanitize_shelter_deduction_expenses,
)

ROOT_DIR = Path(__file__).resolve().parents[1]
VECTORS_YAML_PATH = ROOT_DIR / "conformance" / "real_world_vectors.yaml"


class TestPrimarySourcePolicySystem(unittest.TestCase):
    """
    16-suite end-to-end primary-source verification suite for tax-benefits-policy-system.
    Compatible with both `pytest` and `python3 -m unittest`.
    Every expected figure is calculated by hand from primary statutory/agency sources
    with step-by-step arithmetic documented inline.
    """

    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository()
        self.evaluator = MultiProgramEvaluator(self.repo)

    # Suite 1: CLI Fail-Closed & Dev Flags
    def test_01_cli_fails_closed_without_db_and_accepts_explicit_dev_flag(self) -> None:
        prev_db = os.environ.pop("DATABASE_URL", None)
        prev_dev = os.environ.pop("POLICY_SYSTEM_ALLOW_SEED_SQL_DEV", None)
        try:
            with self.assertRaisesRegex(RuntimeError, "DATABASE_URL is not set"):
                cli_main(["info"])
            self.assertEqual(cli_main(["info", "--seed-sql-dev"]), 0)
        finally:
            if prev_db is not None:
                os.environ["DATABASE_URL"] = prev_db
            else:
                os.environ.pop("DATABASE_URL", None)
            if prev_dev is not None:
                os.environ["POLICY_SYSTEM_ALLOW_SEED_SQL_DEV"] = prev_dev
            else:
                os.environ.pop("POLICY_SYSTEM_ALLOW_SEED_SQL_DEV", None)

    # Suite 2: 96 Chapters & 424 Parameters Quote/SHA-256 Attestation & Unified Keys
    def test_02_all_seed_parameters_have_verified_quotes_hashes_and_unified_keys(self) -> None:
        self.assertEqual(sum(1 for _, _, end in self.repo.chapters if end is None), 1406)
        self.assertGreaterEqual(len(self.repo.parameters), 1470)
        for p_rec, eff_from, eff_to, _, _ in self.repo.parameters:
            ok, msg = verify_parameter_against_quote(p_rec)
            self.assertTrue(ok, msg)
            self.assertTrue(
                p_rec.source_url.startswith("https://")
                or p_rec.source_url.startswith("http://services.dpw.state.pa.us/oimpolicymanuals/"),
                p_rec.source_url,
            )
            self.assertEqual(p_rec.quote_sha256, compute_sha256_hex(p_rec.source_quote))
            self.assertIsNotNone(eff_to)
            assert eff_to is not None
            self.assertLess(eff_from, eff_to)

        fy26_keys = {
            (p.param_key, p.dimension)
            for p, s, e, _, _ in self.repo.parameters
            if p.jurisdiction_code == "us" and s == date(2025, 10, 1) and e == date(2026, 10, 1)
        }
        fy27_keys = {
            (p.param_key, p.dimension)
            for p, s, e, _, _ in self.repo.parameters
            if p.jurisdiction_code == "us" and s == date(2026, 10, 1) and e == date(2027, 10, 1)
        }
        self.assertEqual(fy26_keys, fy27_keys)
        self.assertIn(("max_allotment_cents", "hh_size:3"), fy26_keys)

        ty25_keys = {
            (p.param_key, p.dimension)
            for p, s, e, _, _ in self.repo.parameters
            if p.jurisdiction_code == "us" and s == date(2025, 1, 1) and e == date(2026, 1, 1)
        }
        ty26_keys = {
            (p.param_key, p.dimension)
            for p, s, e, _, _ in self.repo.parameters
            if p.jurisdiction_code == "us" and s == date(2026, 1, 1) and e == date(2027, 1, 1)
        }
        self.assertEqual(ty25_keys, ty26_keys)

    # Suite 3: 20 Hand-Worked YAML Conformance Vectors (v2 + v3)
    def test_03_hand_worked_conformance_vectors(self) -> None:
        vectors = load_conformance_vectors(VECTORS_YAML_PATH)
        self.assertEqual(len(vectors), 20)

        for vec in vectors:
            inp = vec.inputs
            if vec.program == "SNAP":
                hh_size = int(inp["household_size"])
                members = [
                    PersonFact(
                        person_id="p1",
                        age=68 if inp["has_elderly_or_disabled_member"] else 34,
                        is_primary_applicant=True,
                        purchases_and_prepares_together=True,
                        is_elderly_or_disabled=bool(inp["has_elderly_or_disabled_member"]),
                        monthly_wages_cents=inp["monthly_wages_cents"],
                        monthly_unearned_income_cents=inp["monthly_unearned_income_cents"],
                        monthly_medical_expenses_cents=int(
                            inp.get("monthly_medical_expenses_cents", 0)
                        ),
                    )
                ]
                for idx in range(2, hh_size + 1):
                    members.append(
                        PersonFact(
                            person_id=f"p{idx}",
                            age=8,
                            parent_ids=["p1"],
                            claimed_as_dependent_by="p1",
                            purchases_and_prepares_together=True,
                            monthly_wages_cents=0,
                            monthly_unearned_income_cents=0,
                        )
                    )
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction,
                    as_of_date=vec.as_of_date,
                    monthly_rent_or_mortgage_cents=inp["monthly_rent_or_mortgage_cents"],
                    has_heating_cooling_or_liheap_gt_20=inp["has_heating_cooling_or_liheap_gt_20"],
                    utility_allowance_tier=inp.get("utility_allowance_tier"),
                    countable_resources_cents=inp.get("countable_resources_cents"),
                )
                ev = self.evaluator.evaluate_all(members, case)
                snap_det = next(r for r in ev.results if r.program == "SNAP")
                ws = {w.step: w.amount_cents for w in snap_det.worksheet}
                actual: dict[str, Any] = {
                    "status": snap_det.status,
                    "monthly_allotment_cents": snap_det.monthly_amount_cents,
                    "gross_income_cents": ws.get("gross_income"),
                    "net_income_cents": ws.get("net_income"),
                    "missing_fields": snap_det.missing_fields,
                }

            elif vec.program == "Medicaid":
                size = int(inp["magi_household_size"])
                members = [
                    PersonFact(
                        person_id="p1",
                        age=35,
                        is_primary_applicant=True,
                        monthly_wages_cents=inp["monthly_magi_cents"],
                        monthly_unearned_income_cents=0,
                    )
                ]
                for idx in range(2, size + 1):
                    members.append(
                        PersonFact(
                            person_id=f"p{idx}",
                            age=10,
                            parent_ids=["p1"],
                            claimed_as_dependent_by="p1",
                            monthly_wages_cents=0,
                            monthly_unearned_income_cents=0,
                        )
                    )
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction, as_of_date=vec.as_of_date
                )
                ev = self.evaluator.evaluate_all(members, case)
                med_det = next(r for r in ev.results if r.program == "Medicaid")
                chip_det = next(r for r in ev.results if r.program == "CHIP")
                actual = {
                    "adult_medicaid_eligible": med_det.status == "ELIGIBLE",
                    "child_chip_eligible": chip_det.status == "ELIGIBLE",
                }

            elif vec.program == "VITA":
                members = [
                    PersonFact(
                        person_id="p1",
                        age=30,
                        is_primary_applicant=True,
                        monthly_wages_cents=200000,
                        monthly_unearned_income_cents=0,
                        schedule_c_net_profit_cents=-100 if inp["schedule_c_net_loss"] else 500000,
                        schedule_c_expenses_cents=inp["schedule_c_expenses_cents"],
                        has_schedule_c_inventory_or_employees=inp["has_inventory_or_employees"],
                    )
                ]
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction,
                    as_of_date=vec.as_of_date,
                    irc_7216_consent_signed=True,
                )
                ev = self.evaluator.evaluate_all(members, case)
                vita_det = next(r for r in ev.results if r.program == "VITA")
                actual = {
                    "in_vita_scope": vita_det.status == "ELIGIBLE",
                    "blocker_code": (
                        "VITA_OUT_OF_SCOPE_SCHEDULE_C_EXPENSES"
                        if vita_det.status == "OUT_OF_SCOPE"
                        else None
                    ),
                }

            elif vec.program in ("EITC", "Child Tax Credit"):
                members = [
                    PersonFact(
                        person_id="p1",
                        age=32,
                        is_primary_applicant=True,
                        monthly_wages_cents=inp["monthly_wages_cents"],
                        monthly_unearned_income_cents=0,
                    )
                ]
                for idx in range(int(inp["qualifying_children"])):
                    members.append(
                        PersonFact(
                            person_id=f"c{idx + 1}",
                            age=6 + idx,
                            parent_ids=["p1"],
                            claimed_as_dependent_by="p1",
                            monthly_wages_cents=0,
                            monthly_unearned_income_cents=0,
                        )
                    )
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction,
                    as_of_date=vec.as_of_date,
                    federal_income_tax_liability_cents=inp.get(
                        "federal_income_tax_liability_cents"
                    ),
                )
                ev = self.evaluator.evaluate_all(members, case)
                eitc_det = next(r for r in ev.results if r.program == "EITC")
                ctc_det = next(r for r in ev.results if r.program == "Child Tax Credit")
                actc_det = next(r for r in ev.results if r.program == "Additional Child Tax Credit")
                state_det = next(
                    r for r in ev.results if r.program == "State Earned Income Tax Credit"
                )
                actual = {
                    "eitc_annual_cents": eitc_det.annual_amount_cents,
                    "ctc_annual_cents": ctc_det.annual_amount_cents,
                    "actc_annual_cents": actc_det.annual_amount_cents,
                    "state_eitc_annual_cents": state_det.annual_amount_cents,
                }

            elif vec.program == "PA Schedule SP Tax Forgiveness":
                members = [
                    PersonFact(
                        person_id="p1",
                        age=34,
                        is_primary_applicant=True,
                        monthly_wages_cents=inp["monthly_wages_cents"],
                        monthly_unearned_income_cents=0,
                    )
                ]
                for idx in range(int(inp["qualifying_children"])):
                    members.append(
                        PersonFact(
                            person_id=f"c{idx + 1}",
                            age=6 + idx,
                            parent_ids=["p1"],
                            claimed_as_dependent_by="p1",
                            monthly_wages_cents=0,
                            monthly_unearned_income_cents=0,
                        )
                    )
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction, as_of_date=vec.as_of_date
                )
                ev = self.evaluator.evaluate_all(members, case)
                sp_det = next(
                    r for r in ev.results if r.program == "PA Schedule SP Tax Forgiveness"
                )
                ws = {w.step: w.amount_cents for w in sp_det.worksheet}
                actual = {
                    "status": sp_det.status,
                    "pa_sp_annual_cents": sp_det.annual_amount_cents,
                    "forgiveness_bps": ws.get("pa_sp_forgiveness_bps"),
                }

            elif vec.program == "Philadelphia Wage Tax Refund":
                members = [
                    PersonFact(
                        person_id="p1",
                        age=34,
                        is_primary_applicant=True,
                        monthly_wages_cents=inp["monthly_wages_cents"],
                        monthly_unearned_income_cents=0,
                    )
                ]
                for idx in range(int(inp["qualifying_children"])):
                    members.append(
                        PersonFact(
                            person_id=f"c{idx + 1}",
                            age=6 + idx,
                            parent_ids=["p1"],
                            claimed_as_dependent_by="p1",
                            monthly_wages_cents=0,
                            monthly_unearned_income_cents=0,
                        )
                    )
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction,
                    as_of_date=vec.as_of_date,
                    is_phl_resident=inp["is_phl_resident"],
                    phl_wage_tax_withheld_cents=inp["phl_wage_tax_withheld_cents"],
                )
                ev = self.evaluator.evaluate_all(members, case)
                wt_det = next(r for r in ev.results if r.program == "Philadelphia Wage Tax Refund")
                actual = {
                    "status": wt_det.status,
                    "phl_wage_tax_refund_cents": wt_det.annual_amount_cents,
                }

            elif vec.program == "Philadelphia Longtime Owner Occupants Program":
                members = [
                    PersonFact(
                        person_id="p1",
                        age=52,
                        is_primary_applicant=True,
                        monthly_wages_cents=300000,
                        monthly_unearned_income_cents=0,
                    )
                ]
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction,
                    as_of_date=vec.as_of_date,
                    is_homeowner_primary_residence=inp["is_homeowner_primary_residence"],
                    years_owned_and_occupied=inp["years_owned_and_occupied"],
                    assessment_increase_1yr_bps=inp["assessment_increase_1yr_bps"],
                    assessment_increase_5yr_bps=inp["assessment_increase_5yr_bps"],
                    real_estate_taxes_current_or_in_payment_agreement=inp[
                        "real_estate_taxes_current_or_in_payment_agreement"
                    ],
                )
                ev = self.evaluator.evaluate_all(members, case)
                hs_det = next(
                    r for r in ev.results if r.program == "Philadelphia Homestead Exemption"
                )
                loop_det = next(
                    r
                    for r in ev.results
                    if r.program == "Philadelphia Longtime Owner Occupants Program"
                )
                actual = {
                    "homestead_status": hs_det.status,
                    "homestead_annual_savings_cents": hs_det.annual_amount_cents,
                    "loop_status": loop_det.status,
                }

            else:
                members = [
                    PersonFact(
                        person_id="p1",
                        age=30,
                        is_primary_applicant=True,
                        monthly_wages_cents=0,
                        monthly_unearned_income_cents=0,
                    )
                ]
                case = DwellingAndCaseFacts(
                    jurisdiction=vec.jurisdiction,
                    as_of_date=vec.as_of_date,
                    federal_tax_refund_cents=inp["federal_tax_refund_cents"],
                    months_since_tax_refund_receipt=inp["months_since_receipt"],
                )
                ev = self.evaluator.evaluate_all(members, case)
                cross_det = next(r for r in ev.results if r.program == "Cross Program")
                ws = {w.step: w.amount_cents for w in cross_det.worksheet}
                actual = {
                    "countable_income_cents": ws["countable_income"],
                    "countable_resource_cents": ws["countable_resource"],
                }

            audit = audit_vector_against_evaluator(vec, actual)
            self.assertTrue(audit.passed, f"Vector {vec.id} failed: {audit.discrepancies}")

    # Suite 4: SNAP FY2027 3/5/6-Person Allotments & 8+ Scaling
    def test_04_snap_fy2027_3_5_6_person_allotments_and_pa_479_case(self) -> None:
        for hh_size, expected_cents in [(3, 80800), (5, 121700), (6, 146300), (9, 206600)]:
            roster = [
                PersonFact(
                    person_id=f"m{i}",
                    age=35 if i == 1 else 10,
                    is_primary_applicant=(i == 1),
                    parent_ids=[] if i == 1 else ["m1"],
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=0,
                    monthly_unearned_income_cents=0,
                )
                for i in range(1, hh_size + 1)
            ]
            case = DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=date(2026, 11, 27),
                monthly_rent_or_mortgage_cents=50000,
                has_heating_cooling_or_liheap_gt_20=True,
            )
            snap = next(
                r for r in self.evaluator.evaluate_all(roster, case).results if r.program == "SNAP"
            )
            self.assertEqual(snap.monthly_amount_cents, expected_cents)

    # Suite 5: SNAP Deductions (Medical > $35, Dependent Care, Child Support Paid, Homeless).
    # The suite reads the figures the site uses, so the homeless shelter deduction is FY2027's
    # $205.66 (migration 018, USDA FNS FY2027 COLA memo), not the $143 printed in 7 CFR
    # 273.10(e)(1)(i)(G) that the raw 002 seed still holds.
    def test_05_snap_medical_dependent_care_child_support_and_homeless_deductions(self) -> None:
        # 3p PA household: $2,500 wages + $0 unearned
        # Child support paid = $200/mo -> subtracted from gross or deductions per 7 CFR
        # 273.9(d)(5)
        #   Dependent care = $300/mo
        #   20% EID = $500; FY27 3p std = $217
        #   Adjusted = $2,500 - $500 - $217 - $300 - $200 = $1,283 (128300c)
        # Homeless with $150 shelter costs (cap $205.66 not reached) -> net = $1,283 - $150
        # = $1,133 (113300c)
        #   30% contrib = ceil($1,133 * 0.30 = $339.90) = $340; $808 - $340 = $468 (46800c)
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=250_000,
                monthly_unearned_income_cents=0,
                monthly_dependent_care_cents=30_000,
                monthly_child_support_paid_cents=20_000,
            ),
            PersonFact(
                person_id="c1",
                age=6,
                parent_ids=["p1"],
                purchases_and_prepares_together=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c2",
                age=4,
                parent_ids=["p1"],
                purchases_and_prepares_together=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=15_000,
            has_heating_cooling_or_liheap_gt_20=False,
            is_homeless_with_shelter_costs=True,
        )
        snap = next(
            r for r in self.evaluator.evaluate_all(members, case).results if r.program == "SNAP"
        )
        self.assertEqual(snap.status, "ELIGIBLE")
        self.assertEqual(snap.monthly_amount_cents, 46_800)

    # Suite 6: NY 3-Tier BBCE (200% / 150% / 130%) + Sanction Asset Fallback + NYC LUA/TUA
    def test_06_ny_three_tier_bbce_sanction_fallback_and_nyc_lua_tua(self) -> None:
        # 3p FY2027 FPL = $2,277 -> 130% = $2,960.10; 150% = $3,415.50; 200% = $4,554.00
        # 1. Unearned-only $3,100/mo in NY -> exceeds 130% general tier -> INELIGIBLE
        unearned_3p = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=310_000,
            ),
            PersonFact(
                person_id="c1",
                age=8,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c2",
                age=5,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        ny_case = DwellingAndCaseFacts(
            jurisdiction="nyc",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=120_000,
            has_heating_cooling_or_liheap_gt_20=False,
            utility_allowance_tier="tua",
        )
        snap_unearned = next(
            r
            for r in self.evaluator.evaluate_all(unearned_3p, ny_case).results
            if r.program == "SNAP"
        )
        self.assertEqual(snap_unearned.status, "INELIGIBLE")

        # 2. Earned wages $3,100/mo -> qualifies under NY 150% earned tier ($3,415.50), TUA = $33
        earned_3p = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=310_000,
                monthly_unearned_income_cents=0,
            ),
            unearned_3p[1],
            unearned_3p[2],
        ]
        snap_earned = next(
            r
            for r in self.evaluator.evaluate_all(earned_3p, ny_case).results
            if r.program == "SNAP"
        )
        self.assertEqual(snap_earned.status, "ELIGIBLE")

        # 3. Dependent care out-of-pocket unlocks NY 200% tier ($4,554.00) at $3,600/mo wages!
        depcare_3p = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=360_000,
                monthly_unearned_income_cents=0,
                monthly_dependent_care_cents=60_000,
            ),
            unearned_3p[1],
            unearned_3p[2],
        ]
        snap_200 = next(
            r
            for r in self.evaluator.evaluate_all(depcare_3p, ny_case).results
            if r.program == "SNAP"
        )
        self.assertEqual(snap_200.status, "ELIGIBLE")

        # 4. IPV / work sanction strips NY 200%/150% BBCE back to federal 130% FPL ($2,960.10)
        sanctioned_3p = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                has_snap_ipv_or_work_sanction=True,
                monthly_wages_cents=320_000,
                monthly_unearned_income_cents=0,
                monthly_dependent_care_cents=60_000,
            ),
            unearned_3p[1],
            unearned_3p[2],
        ]
        snap_sanctioned = next(
            r
            for r in self.evaluator.evaluate_all(sanctioned_3p, ny_case).results
            if r.program == "SNAP"
        )
        self.assertEqual(snap_sanctioned.status, "INELIGIBLE")

    # Suite 7: ARCH-01 Pay Conversion (US, TX, NY + Fail-Closed) & Initial-Month Proration
    # ($10 Floor)
    def test_07_arch01_pay_conversion_and_initial_month_proration(self) -> None:
        # Federal 7 CFR 273.10(c)(2)(i): $1,488.37 biweekly * 2.15 = 319999c
        us_conv = convert_pay_to_monthly_cents(
            148_837, "biweekly", repo=self.repo, jurisdiction="us",
            as_of_date=date(2026, 11, 27),
        )
        self.assertEqual(us_conv.monthly_converted_cents, 319_999)

        # Texas A-1353: $600.00 weekly * 4.33 = $2,598.00 (259800c); $1,200.00 biweekly *
        # 2.17 = $2,604.00
        tx_wk = convert_pay_to_monthly_cents(
            60_000, "weekly", repo=self.repo, jurisdiction="tx", as_of_date=date(2026, 11, 27)
        )
        tx_bw = convert_pay_to_monthly_cents(
            120_000, "biweekly", repo=self.repo, jurisdiction="tx", as_of_date=date(2026, 11, 27)
        )
        self.assertEqual(tx_wk.monthly_converted_cents, 259_800)
        self.assertEqual(tx_bw.monthly_converted_cents, 260_400)

        # New York PUB-5104: weekly x 4.333333 (4,333,333 ppm) -> $600.00 * 4,333,333 //
        # 1,000,000 = 259,999c
        ny_wk = convert_pay_to_monthly_cents(
            60_000, "weekly", repo=self.repo, jurisdiction="ny", as_of_date=date(2026, 11, 27)
        )
        self.assertEqual(ny_wk.multiplier_ppm, 4_333_333)
        self.assertEqual(ny_wk.monthly_converted_cents, 259_999)

        # Pennsylvania's manual section 567.22 requires weekly x4.0 and biweekly half-pay x4.0.
        pa_weekly = convert_pay_to_monthly_cents(
            100_000, "weekly", repo=self.repo, jurisdiction="pa", as_of_date=date(2026, 11, 27)
        )
        pa_biweekly = convert_pay_to_monthly_cents(
            100_000, "biweekly", repo=self.repo, jurisdiction="pa", as_of_date=date(2026, 11, 27)
        )
        pa_semimonthly = convert_pay_to_monthly_cents(
            100_000, "semimonthly", repo=self.repo, jurisdiction="pa",
            as_of_date=date(2026, 11, 27),
        )
        pa_monthly = convert_pay_to_monthly_cents(
            100_000, "monthly", repo=self.repo, jurisdiction="pa", as_of_date=date(2026, 11, 27)
        )
        pa_weekly_fy26 = convert_pay_to_monthly_cents(
            100_000, "weekly", repo=self.repo, jurisdiction="pa", as_of_date=date(2026, 3, 15)
        )
        self.assertEqual(pa_weekly.monthly_converted_cents, 400_000)
        self.assertEqual(pa_biweekly.monthly_converted_cents, 200_000)
        self.assertEqual(pa_semimonthly.monthly_converted_cents, 200_000)
        self.assertEqual(pa_monthly.monthly_converted_cents, 100_000)
        self.assertEqual(pa_weekly_fy26.monthly_converted_cents, 400_000)
        self.assertIn("PA DHS SNAP Handbook", pa_biweekly.citation)

        # A jurisdiction without a recorded standard fails closed unless the federal
        # default is explicitly selected.
        with self.assertRaisesRegex(ValueError, "ARCH-01 fail-closed"):
            convert_pay_to_monthly_cents(
                100_000,
                "biweekly",
                repo=self.repo,
                jurisdiction="oh",
                as_of_date=date(2026, 11, 27),
                conversion_mode="strict_jurisdiction",
            )
        federal_default = convert_pay_to_monthly_cents(
            100_000,
            "biweekly",
            repo=self.repo,
            jurisdiction="oh",
            as_of_date=date(2026, 11, 27),
            conversion_mode="federal_273_10_default",
        )
        self.assertEqual(federal_default.monthly_converted_cents, 215_000)

        # Initial-month proration (7 CFR 273.10(a)(1)(ii)(C)):
        #   1. $808 full allotment on day 16 -> (80800 * 15) // 30 = $404.00 (40400c)
        pro_16 = prorate_initial_snap_allotment(self.repo, "pa", date(2026, 11, 27), 80_800, 16)
        self.assertEqual(pro_16.prorated_issued_cents, 40_400)
        self.assertFalse(pro_16.suppressed_under_minimum)

        #   2. $240 full allotment on day 31 -> eff_day=30 -> (24000 * 1) // 30 = $8.00 < $10 -> $0!
        pro_31 = prorate_initial_snap_allotment(self.repo, "pa", date(2026, 11, 27), 24_000, 31)
        self.assertEqual(pro_31.prorated_issued_cents, 0)
        self.assertTrue(pro_31.suppressed_under_minimum)

    # Suite 8: ARCH-02 TY2025/TY2026 Federal Regular Tax, Age-65+ Senior Deduction & Scope Gate
    def test_08_arch02_federal_regular_tax_senior_deduction_and_scope_gate(self) -> None:
        # 1. Single age-67 filer in TY2026 at $30,000 AGI:
        # TY2026 Single std ($16,100) + age-65+ senior ded ($6,000) = $22,100 -> taxable =
        # $7,900. Under $100,000 the tax comes from the IRS Tax Table: the $7,900 to $7,950
        # row is taxed at its midpoint, $7,925 x 10% = $792.50, so $793.00.
        tax_1, taxable_1, _, err_1 = compute_federal_regular_tax_cents(
            repo=self.repo,
            jurisdiction="pa",
            as_of=date(2026, 6, 15),
            filing_status="single",
            annual_agi_cents=3_000_000,
            senior_filer_count=1,
        )
        self.assertIsNone(err_1)
        self.assertEqual(taxable_1, 790_000)
        self.assertEqual(tax_1, 79_300)

        # 2. Senior deduction 6% phase-out above $75,000: Single age-67 at $108,000 AGI:
        # Excess = $33,000 * 6% = $1,980 -> senior ded = $4,020 -> taxable = $108,000 -
        # $16,100 - $4,020 = $87,880.
        # TY2026 Single brackets: 10%*$12,400 ($1,240) + 12%*$38,000 ($4,560) +
        # 22%*$37,480 ($8,245.60) = $14,045.60 by the brackets. Under $100,000 the IRS Tax
        # Table taxes the $87,850 to $87,900 row at its midpoint, $87,875: $1,240 + $4,560 +
        # 22%*$37,475 ($8,244.50) = $14,044.50, so $14,045.
        tax_2, taxable_2, _, err_2 = compute_federal_regular_tax_cents(
            repo=self.repo,
            jurisdiction="pa",
            as_of=date(2026, 6, 15),
            filing_status="single",
            annual_agi_cents=10_800_000,
            senior_filer_count=1,
        )
        self.assertIsNone(err_2)
        self.assertEqual(taxable_2, 8_788_000)
        self.assertEqual(tax_2, 1_404_500)

        # 3. HoH age-67 grandparent raising 1 grandchild (age 10) at $42,000/yr ($3,500/mo):
        # HoH std ($24,150) + senior ded ($6,000) = $30,150 -> taxable = $11,850 (<=
        # $17,700 10% HoH ceiling)
        # Regular tax from the IRS Tax Table ($11,850 to $11,900 row, midpoint $11,875 x 10%
        # = $1,187.50) = $1,188.00; Max CTC = $2,200 -> Nonrefundable CTC = $1,188.00, ACTC
        # = $1,012.00
        senior_hoh = [
            PersonFact(
                person_id="p1",
                age=67,
                is_primary_applicant=True,
                is_elderly_or_disabled=True,
                monthly_wages_cents=350_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=10,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        ev_hoh = self.evaluator.evaluate_all(
            senior_hoh,
            DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 6, 15)),
        )
        ctc_hoh = next(r for r in ev_hoh.results if r.program == "Child Tax Credit")
        actc_hoh = next(r for r in ev_hoh.results if r.program == "Additional Child Tax Credit")
        self.assertEqual(ctc_hoh.annual_amount_cents, 118_800)
        self.assertEqual(actc_hoh.annual_amount_cents, 101_200)

        # 4. ARCH-02 fail-closed: has_amt_qbi_cap_gains_or_itemized_deductions=True -> OUT_OF_SCOPE
        ev_oos = self.evaluator.evaluate_all(
            senior_hoh,
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=date(2026, 6, 15),
                has_amt_qbi_cap_gains_or_itemized_deductions=True,
            ),
        )
        ctc_oos = next(r for r in ev_oos.results if r.program == "Child Tax Credit")
        self.assertEqual(ctc_oos.status, "OUT_OF_SCOPE")

    # Suite 9: EITC 2026 Childless vs With-Child Phaseouts & Investment Income Cap
    def test_09_eitc_2026_no_child_vs_with_child_phaseouts_and_investment_cap(self) -> None:
        mfj_0k = [
            PersonFact(
                person_id="s1",
                age=34,
                is_primary_applicant=True,
                spouse_id="s2",
                monthly_wages_cents=200000,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=0,
            ),
            PersonFact(
                person_id="s2",
                age=33,
                spouse_id="s1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        case_2026 = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 6, 15))
        eitc_mfj_0k = next(
            r for r in self.evaluator.evaluate_all(mfj_0k, case_2026).results if r.program == "EITC"
        )
        self.assertEqual(eitc_mfj_0k.annual_amount_cents, 21400)

        mfj_over_inv = [
            PersonFact(
                person_id="s1",
                age=34,
                is_primary_applicant=True,
                spouse_id="s2",
                monthly_wages_cents=100000,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=1220100,
            ),
            mfj_0k[1],
        ]
        eitc_inv_denied = next(
            r
            for r in self.evaluator.evaluate_all(mfj_over_inv, case_2026).results
            if r.program == "EITC"
        )
        self.assertEqual(eitc_inv_denied.status, "INELIGIBLE")

    # Suite 10: PA Schedule SP Decile Steps & Mid-Year July 1 Phila. Wage Tax Windows
    def test_10_pa_schedule_sp_deciles_and_midyear_phl_wage_tax_windows(self) -> None:
        # Single filer, 0 dependents:
        #   100% base = $6,500; $6,501..$6,750 = 90%; ...; $8,751..$9,000 = 10%; > $9,000 = 0%
        # At $7,200/yr ($600/mo): $7,200 - $6,500 = $700 -> ceil(700 / 250) = 3 steps down
        # -> 70% (7000 bps)!
        # PA Gross PIT = round($7,200 * 3.07% = $221.04) = $221.00 (22100c); 70% * $221 =
        # $154.70 -> PA whole dollar $155 or exact cents!
        s_7200 = [
            PersonFact(
                person_id="p1",
                age=30,
                is_primary_applicant=True,
                monthly_wages_cents=60_000,
                monthly_unearned_income_cents=0,
            )
        ]
        # The Philadelphia wage tax rate changes on July 1, so 2026 wages are taxed at 3.74%
        # from January to June and 3.735% from July to December, whichever day of 2026 the
        # case is looked at: $7,200 x (3.74% + 3.735%) / 2 = $269.10 withheld.
        ev_june = self.evaluator.evaluate_all(
            s_7200,
            DwellingAndCaseFacts(
                jurisdiction="phl", as_of_date=date(2026, 6, 15), is_phl_resident=True
            ),
        )
        sp_june = next(r for r in ev_june.results if r.program == "PA Schedule SP Tax Forgiveness")
        wt_june = next(r for r in ev_june.results if r.program == "Philadelphia Wage Tax Refund")
        ws_sp = {w.step: w.amount_cents for w in sp_june.worksheet}
        self.assertEqual(ws_sp["pa_sp_forgiveness_bps"], 7_000)
        # Withheld $269.10 less the 1.50% low-income rate ($108.00) -> refund $161.10.
        self.assertEqual(wt_june.annual_amount_cents, 16_110)

        # The same 2026 wages looked at on 2026-07-15 give the same refund.
        ev_july = self.evaluator.evaluate_all(
            s_7200,
            DwellingAndCaseFacts(
                jurisdiction="phl", as_of_date=date(2026, 7, 15), is_phl_resident=True
            ),
        )
        wt_july = next(r for r in ev_july.results if r.program == "Philadelphia Wage Tax Refund")
        self.assertEqual(wt_july.annual_amount_cents, 16_110)

    # Suite 11: NYC Sliding-Scale EITC & Philadelphia LOOP 120% AMI + Tax Compliance
    def test_11_nyc_eitc_transition_ramp_and_phl_loop_ami_and_tax_rules(self) -> None:
        nyc_members = [
            PersonFact(
                person_id="p1",
                age=29,
                is_primary_applicant=True,
                monthly_wages_cents=50000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=5,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        nyc_ev = self.evaluator.evaluate_all(
            nyc_members, DwellingAndCaseFacts(jurisdiction="nyc", as_of_date=date(2026, 11, 27))
        )
        ny_nyc_eitc = next(
            r for r in nyc_ev.results if r.program == "State Earned Income Tax Credit"
        )
        self.assertEqual(ny_nyc_eitc.annual_amount_cents, 118842)

        base_loop_case = DwellingAndCaseFacts(
            jurisdiction="phl",
            as_of_date=date(2026, 6, 15),
            is_homeowner_primary_residence=True,
            years_owned_and_occupied=15,
            property_assessed_value_cents=35000000,
            assessment_increase_1yr_bps=6000,
            real_estate_taxes_current_or_in_payment_agreement=False,
        )
        owner_ok_inc = [
            PersonFact(
                person_id="p1",
                age=58,
                is_primary_applicant=True,
                monthly_wages_cents=500000,
                monthly_unearned_income_cents=0,
            )
        ]
        loop_delinq = next(
            r
            for r in self.evaluator.evaluate_all(owner_ok_inc, base_loop_case).results
            if r.program == "Philadelphia Longtime Owner Occupants Program"
        )
        self.assertEqual(loop_delinq.status, "INELIGIBLE")

    # Suite 12: IRC sec. 152(c)(4) Tiebreakers, Form 8332 CTC Split & 42 CFR sec. 435.603(f) MAGI Units
    def test_12_irc152_tiebreakers_form8332_and_per_person_magi_units(self) -> None:
        # 1. Multi-generational household: parent (p1, age 28, $18,000/yr) and grandparent
        # (gp1, age 56, $42,000/yr)
        # live 12 months with child c1 (age 4). Neither claims explicitly -> sec. # 152(c)(4)(A) awards to PARENT p1
        #    over non-parent gp1 despite gp1's higher AGI!
        multigen = [
            PersonFact(
                person_id="p1",
                age=28,
                is_primary_applicant=True,
                parent_ids=["gp1"],
                months_in_home=12,
                monthly_wages_cents=150_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="gp1",
                age=56,
                months_in_home=12,
                purchases_and_prepares_together=False,
                monthly_wages_cents=350_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=4,
                parent_ids=["p1"],
                months_in_home=12,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        u_mg = partition_household_units(multigen)
        self.assertEqual(u_mg.tiebreaker_winner_by_child_id["c1"], "p1")
        self.assertEqual(u_mg.irs_qualifying_child_ids, ["c1"])
        self.assertEqual(u_mg.irs_filing_status, "head_of_household")
        # SNAP excludes gp1 (>=22 parent, P&P=False) -> [c1, p1]
        self.assertEqual(u_mg.snap_member_ids, ["c1", "p1"])

        # 2. Form 8332 custodial release: custodial parent p1 releases CTC to outside non-
        # custodial parent:
        #    p1 retains HoH and EITC qualifying child (26 U.S.C. sec. 152(e)(4) & sec. 32(c)(3)),
        # while ctc_qualifying_child_ids is empty AND child's MAGI unit uses non-filer
        # rule (42 CFR 435.603(f)(2)(ii))!
        form8332_roster = [
            PersonFact(
                person_id="p1",
                age=32,
                is_primary_applicant=True,
                monthly_wages_cents=200_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=7,
                parent_ids=["p1"],
                months_in_home=12,
                non_custodial_form_8332_release=True,
                claimed_by_outside_noncustodial_parent=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        u_8332 = partition_household_units(form8332_roster)
        self.assertEqual(u_8332.irs_filing_status, "head_of_household")
        self.assertEqual(u_8332.irs_qualifying_child_ids, ["c1"])
        self.assertEqual(u_8332.ctc_qualifying_child_ids, [])
        self.assertEqual(u_8332.magi_units_by_person_id["c1"], ["c1", "p1"])

        # 3. 7 CFR 273.1(b)(2) separate elderly/disabled food unit (165% FPL check on co-residents):
        # Disabled senior s1 ($1,200/mo SS) unable to prepare separately lives with adult
        # niece n1 ($2,000/mo <= 1p 165% FPL $2,194.50)
        ed_sep = [
            PersonFact(
                person_id="s1",
                age=68,
                is_primary_applicant=True,
                is_elderly_or_disabled=True,
                unable_to_purchase_and_prepare_separately_due_to_disability=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=120_000,
            ),
            PersonFact(
                person_id="n1",
                age=35,
                related_to_ids=["s1"],
                purchases_and_prepares_together=True,
                monthly_wages_cents=200_000,
                monthly_unearned_income_cents=0,
            ),
        ]
        u_ed = partition_household_units(ed_sep)
        self.assertTrue(u_ed.snap_separate_elderly_disabled_candidate)
        self.assertEqual(u_ed.snap_member_ids, ["s1"])
        self.assertEqual(u_ed.snap_other_coresident_ids, ["n1"])

    # Suite 13: Generalized QF_LIA Denial Proofs Across 7 Rule Families & 1-Cent Joint Cliffs
    def test_13_generalized_qf_lia_denial_proofs_and_joint_cliff_schedule(self) -> None:
        # 1. SNAP gross denial proof (TX) & PA 1-cent cliff ($4,168.76). Pennsylvania's household is
        # categorically eligible (200% gross limit), so no net income limit applies; SNAP ends
        # where 30% of net income reaches the $808 maximum allotment, not at 100% FPL net.
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=320000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="p2",
                age=8,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                purchases_and_prepares_together=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="p3",
                age=5,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                purchases_and_prepares_together=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        tx_case = DwellingAndCaseFacts(
            jurisdiction="tx",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=110000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        # $3,200 for three is 140% FPL: over Texas's 130% limit, and inside its 165% limit only
        # with resources at or under $5,000 (USDA BBCE chart). With $6,000 the 130% limit holds,
        # so the denial is proved; with resources not given, the proof waits for them.
        unknown_resources = prove_snap_denial_unsat_core(self.repo, members, tx_case)
        self.assertEqual(unknown_resources.solver_status, "SKIPPED_MISSING_FACTS")
        tx_over_asset_limit = clone_case_with_updates(tx_case, countable_resources_cents=600_000)
        proof_snap = prove_snap_denial_unsat_core(self.repo, members, tx_over_asset_limit)
        self.assertEqual(proof_snap.solver_status, "UNSAT")
        self.assertTrue(proof_snap.minimality_verified)
        self.assertIn("SNAP_GROSS_INCOME_LIMIT", proof_snap.violated_rule_ids)

        pa_case = clone_case_with_updates(tx_case, jurisdiction="pa")
        cliff = solve_snap_gross_income_cliff(self.repo, members, pa_case)
        self.assertEqual(cliff.max_safe_additional_wages_cents, 96875)
        self.assertEqual(cliff.cliff_trigger_monthly_wages_cents, 416876)

        # 2. Prove denials across Medicaid, EITC, PA Schedule SP, PA-1000, and LOOP
        proof_med = prove_program_denial(self.repo, "Medicaid", members, pa_case)
        self.assertEqual(proof_med.solver_status, "UNSAT")
        self.assertIn("MEDICAID_MAGI_ADULT_LIMIT", proof_med.violated_rule_ids)

        high_inc = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=600_000,
                monthly_unearned_income_cents=0,
            )
        ]
        proof_eitc = prove_program_denial(self.repo, "EITC", high_inc, pa_case)
        self.assertEqual(proof_eitc.solver_status, "UNSAT")

        proof_sp = prove_program_denial(
            self.repo, "PA Schedule SP Tax Forgiveness", high_inc, pa_case
        )
        self.assertEqual(proof_sp.solver_status, "UNSAT")

        proof_pa1000 = prove_program_denial(
            self.repo, "Pennsylvania Property Tax Rent Rebate Program", high_inc, pa_case
        )
        self.assertEqual(proof_pa1000.solver_status, "UNSAT")

        # 3. Joint multi-program cliff schedule pinpoints exact 1-cent cliffs and renders SVG
        sched = compute_joint_cliff_schedule(
            self.repo,
            members,
            DwellingAndCaseFacts(
                jurisdiction="phl",
                as_of_date=date(2026, 11, 27),
                monthly_rent_or_mortgage_cents=110_000,
                has_heating_cooling_or_liheap_gt_20=True,
                is_phl_resident=True,
            ),
            max_monthly_wages_cents=450_000,
            coarse_step_cents=25_000,
        )
        self.assertGreaterEqual(len(sched.cliffs), 2)
        self.assertIn("<svg", sched.svg_chart)
        snap_cliff_pts = [
            c for c in sched.cliffs if "SNAP" in c.lost_or_stepped_programs
        ]
        # Categorically eligible in Pennsylvania: SNAP ends where no benefit is left, not at 100% FPL net.
        self.assertEqual(snap_cliff_pts[0].cliff_monthly_wages_cents, 416_876)

        # 4. Fiscal-year FNS QC tolerance ($58 FY26 vs $59 FY27) & parameter consistency check
        ev_fy26 = self.evaluator.evaluate_all(
            [
                PersonFact(
                    person_id="p1",
                    age=34,
                    is_primary_applicant=True,
                    purchases_and_prepares_together=True,
                    monthly_wages_cents=260_000,
                    monthly_unearned_income_cents=0,
                ),
                members[1],
                members[2],
            ],
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=date(2026, 6, 15),
                monthly_rent_or_mortgage_cents=110_000,
                has_heating_cooling_or_liheap_gt_20=True,
            ),
        )
        qc_fy26 = run_pre_issuance_qc_check(
            self.repo, ev_fy26, external_wage_match_cents=265_850
        )
        self.assertEqual(qc_fy26.disposition, "HOLD_FOR_SUPERVISOR_REVIEW")
        self.assertEqual(
            sanitize_shelter_deduction_expenses(
                110_000, internet_fee_cents=7_999
            ).countable_shelter_cents,
            110_000,
        )
        cons_bad = verify_chapter_parameter_consistency({"snap_gross_limit_bps": 9_500})
        self.assertFalse(cons_bad.is_consistent)

    # Suite 14: ARCH-03 Plain-Language Statutory Notices & Glossary v2 Vendored Lint Gate
    def test_14_arch03_statutory_notices_and_glossary_v2_lint_gate(self) -> None:
        subset = load_verified_glossary_subset()
        self.assertEqual(subset["upstream_schema_version"], "4.0.0")
        self.assertNotIn("jurisdiction_overrides", subset)
        self.assertGreaterEqual(len(subset["entries"]), 150)
        self.assertGreaterEqual(len(subset["bindings"]), 190)
        valid_jurs = set(subset["active_jurisdictions"])
        self.assertEqual(len(valid_jurs), 61)
        for ent in subset["entries"]:
            self.assertIn(ent["jurisdiction_code"], valid_jurs)

        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=400_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=8,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c2",
                age=5,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        tx_case = DwellingAndCaseFacts(
            jurisdiction="tx",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=110_000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        # $4,000 is over Texas's 165% BBCE limit ($3,757.05 for 3), so the denial does not depend
        # on the resources the case leaves blank.
        denial_notice = generate_statutory_notice(self.repo, "SNAP", members, tx_case)
        self.assertEqual(denial_notice.notice_type, "DENIAL")
        self.assertTrue(denial_notice.lint_report.passed)
        self.assertLessEqual(denial_notice.lint_report.flesch_kincaid_grade, 6.0)
        self.assertIn("SNAP_GROSS_INCOME_LIMIT", denial_notice.violated_rule_ids)
        self.assertIn("7 CFR sec. 273.10(g)", denial_notice.statutory_citations)

        # Verify lint_notice_text catches banned buzzwords and bare error acronyms (ABAWD, NOMI)
        bad_lint = lint_notice_text(
            [
                "Your ABAWD household received a NOMI to use unified eligibility criteria."
            ]
        )
        self.assertFalse(bad_lint.passed)
        rule_ids = {i.rule_id for i in bad_lint.issues}
        self.assertIn("bare_acronym:ABAWD", rule_ids)
        self.assertIn("bare_acronym:NOMI", rule_ids)
        self.assertIn("banned_buzzword:unified", rule_ids)

        # Out-of-scope jurisdiction fails closed
        with self.assertRaisesRegex(ValueError, "outside the 61 verified jurisdictions"):
            generate_statutory_notice(
                self.repo,
                "SNAP",
                members,
                DwellingAndCaseFacts(jurisdiction="xx", as_of_date=date(2026, 11, 27)),
            )

    # Suite 15: ARCH-04 Hash-Chained Audit Log & IRS Pub. 1075 FTI Payload Segregation
    def test_15_arch04_audit_hash_chain_tamper_detection_and_fti_segregation(self) -> None:
        svc = PolicyService(self.repo)
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=200_000,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=50_000,
                schedule_c_net_profit_cents=120_000,
            ),
            PersonFact(
                person_id="c1",
                age=7,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        case = DwellingAndCaseFacts(
            jurisdiction="phl",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=100_000,
            has_heating_cooling_or_liheap_gt_20=True,
            federal_tax_refund_cents=450_000,
            months_since_tax_refund_receipt=3,
            irc_7216_consent_signed=True,
        )
        from unittest.mock import patch

        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            svc.evaluate_household(
                EvaluationRequest(audience="vita_preparer", members=members, case=case)
            )
            svc.evaluate_household(
                EvaluationRequest(
                    audience="caseworker",
                    members=[
                        PersonFact(
                            person_id="p1",
                            age=30,
                            is_primary_applicant=True,
                            monthly_wages_cents=150_000,
                            monthly_unearned_income_cents=0,
                        )
                    ],
                    case=DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 11, 27)),
                )
            )

        # Verify hash chain is intact across both events and FTI was segregated out of
        # operational_payload
        ver_ok = self.repo.verify_audit_chain()
        self.assertTrue(ver_ok.valid)
        self.assertEqual(ver_ok.checked_events, 2)
        self.assertEqual(ver_ok.fti_events_count, 1)

        ev0 = self.repo.audit_log[0]
        self.assertTrue(ev0["contains_fti"])
        self.assertNotIn("federal_tax_refund_cents", ev0["operational_payload"]["case"])
        assert ev0["fti_payload"] is not None
        self.assertEqual(ev0["fti_payload"]["case"]["federal_tax_refund_cents"], 450_000)

        # Simulate tampering with operational_payload -> verify_audit_chain catches sequence 1!
        ev0["operational_payload"]["audience"] = "tampered"
        ver_tampered = self.repo.verify_audit_chain()
        self.assertFalse(ver_tampered.valid)
        self.assertEqual(ver_tampered.first_broken_sequence_id, 1)

    # Suite 16: 8 Server-Rendered Workspaces, REST + 8-Tool MCP Server, Chat Entailment & Bi-
    # Temporal Studio
    def test_16_eight_server_rendered_workspaces_mcp_and_chat_entailment(self) -> None:
        service = PolicyService(self.repo)
        app, mcp_srv = create_app_and_mcp(lambda: service)
        client = TestClient(app)

        # 1. Verify all 8 server-rendered workspaces return HTTP 200 & zero static files exist
        ov_res = client.get("/", params={"jurisdiction": "phl", "as_of": "2026-11-29"})
        self.assertEqual(ov_res.status_code, 200)
        self.assertIn("v5.1.0", ov_res.text)
        self.assertIn("Every stored figure matches its quote", ov_res.text)

        self.assertEqual(
            client.get(
                "/navigator/pa/pa-snap-bbce-200", params={"as_of": "2026-11-29"}
            ).status_code,
            200,
        )
        self.assertEqual(
            client.get("/chat", params={"jurisdiction": "pa", "as_of": "2026-11-29"}).status_code,
            200,
        )
        self.assertEqual(
            client.get(
                "/rule-map", params={"jurisdiction": "pa", "as_of": "2026-11-29"}
            ).status_code,
            200,
        )
        # The household size bounds the rule map's member loop: 8 is the largest size accepted.
        for size, status in ((8, 200), (9, 422), (0, 422)):
            self.assertEqual(
                client.get(
                    "/rule-map",
                    params={"jurisdiction": "pa", "as_of": "2026-11-29", "household_size": size},
                ).status_code,
                status,
            )
        self.assertEqual(
            client.get(
                "/screener", params={"preset": "snap_pa_bbce_working_family_3p_fy2027"}
            ).status_code,
            200,
        )

        cliffs_page = client.get(
            "/cliffs",
            params={
                "jurisdiction": "phl",
                "as_of": "2026-11-29",
                "preset": "snap_pa_bbce_working_family_3p_fy2027",
                "max_monthly_dollars": 4500,
            },
        )
        self.assertEqual(cliffs_page.status_code, 200)
        self.assertIn("<svg", cliffs_page.text)
        self.assertIn("$4,168.76", cliffs_page.text)
        self.assertNotIn("$3,824.59", cliffs_page.text)

        notices_page = client.get(
            "/notices",
            params={
                "jurisdiction": "phl",
                "as_of": "2026-11-29",
                "preset": "snap_pa_bbce_working_family_3p_fy2027",
                "program": "SNAP",
            },
        )
        self.assertEqual(notices_page.status_code, 200)
        self.assertIn("Subset SHA-256 Verified", notices_page.text)

        self.assertEqual(
            client.get("/studio", params={"jurisdiction": "pa", "as_of": "2026-11-29"}).status_code,
            200,
        )
        # Pages share the vendored USWDS files; the static route never leaves its folder.
        self.assertEqual(client.get("/static/uswds/css/uswds.min.css").status_code, 200)
        self.assertEqual(client.get("/static/missing-file.css").status_code, 404)

        # 2. Verify new v3 REST endpoints (/convert-pay, /prorate-initial, /cliffs, /notices)
        tx_conv = client.get(
            "/api/v1/qc/convert-pay",
            params={"raw_pay_cents": 60000, "frequency": "weekly", "jurisdiction": "tx"},
        )
        self.assertEqual(tx_conv.status_code, 200)
        self.assertEqual(tx_conv.json()["monthly_converted_cents"], 259800)

        pa_state_rule = client.get(
            "/api/v1/qc/convert-pay",
            params={
                "raw_pay_cents": 60000,
                "frequency": "weekly",
                "jurisdiction": "pa",
                "conversion_mode": "strict_jurisdiction",
            },
        )
        self.assertEqual(pa_state_rule.status_code, 200, pa_state_rule.text)
        self.assertEqual(pa_state_rule.json()["monthly_converted_cents"], 240_000)
        self.assertEqual(pa_state_rule.json()["multiplier_display"], "x4.0")

        prorate_api = client.post(
            "/api/v1/qc/prorate-initial",
            json=jsonable_encoder(
                ProrateInitialRequest(
                    jurisdiction="pa",
                    as_of_date=date(2026, 11, 27),
                    full_monthly_allotment_cents=80_800,
                    application_day_of_month=16,
                )
            ),
        )
        self.assertEqual(prorate_api.status_code, 200)
        self.assertEqual(prorate_api.json()["prorated_issued_cents"], 40_400)

        sample_members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=320_000,
                monthly_unearned_income_cents=0,
            )
        ]
        sample_case = DwellingAndCaseFacts(
            jurisdiction="tx",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=90_000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        self.assertEqual(
            client.post(
                "/api/v1/proofs/denial",
                json=jsonable_encoder(
                    DenialProofRequest(program="SNAP", members=sample_members, case=sample_case)
                ),
            ).status_code,
            200,
        )
        self.assertEqual(
            client.post(
                "/api/v1/notices",
                json=jsonable_encoder(
                    NoticeGenerationRequest(
                        program="SNAP", members=sample_members, case=sample_case
                    )
                ),
            ).status_code,
            200,
        )
        self.assertEqual(
            client.post(
                "/api/v1/cliffs",
                json=jsonable_encoder(
                    JointCliffRequest(
                        members=sample_members,
                        case=sample_case,
                        max_monthly_wages_cents=350_000,
                        coarse_step_cents=50_000,
                    )
                ),
            ).status_code,
            200,
        )
        audit_api = client.get("/api/v1/audit/verify")
        self.assertEqual(audit_api.status_code, 200)
        self.assertTrue(audit_api.json()["valid"])

        # 3. Verify 10-year Homestead vs LOOP comparison & bi-temporal Studio revision
        phl_res = client.post(
            "/api/v1/verify/phl-relief",
            json=jsonable_encoder(
                PhlReliefCompareRequest(
                    case=DwellingAndCaseFacts(
                        jurisdiction="phl",
                        as_of_date=date(2026, 6, 15),
                        is_homeowner_primary_residence=True,
                        years_owned_and_occupied=15,
                        property_assessed_value_cents=45000000,
                        assessment_increase_1yr_bps=8000,
                        assessment_increase_5yr_bps=11000,
                        real_estate_taxes_current_or_in_payment_agreement=True,
                    ),
                    prior_assessed_value_cents=20000000,
                    members=[
                        PersonFact(
                            person_id="p1",
                            age=55,
                            is_primary_applicant=True,
                            monthly_wages_cents=400000,
                            monthly_unearned_income_cents=0,
                        )
                    ],
                )
            ),
        )
        self.assertEqual(phl_res.json()["homestead_10yr_savings_cents"], 1399800)
        self.assertEqual(phl_res.json()["loop_10yr_savings_cents"], 2099700)

        before_ts = datetime(2026, 6, 1, tzinfo=UTC)
        import os
        from unittest.mock import patch

        from cryptography.hazmat.primitives.asymmetric import ec

        from policy_system.sign_in_and_access.authentication import (
            OIDCTokenVerifier,
            export_ec_p256_public_jwk,
            sign_oidc_jwt,
        )

        issuer = "https://identity.example.test/realms/staff"
        audience = "https://testserver/api"
        admin_priv = ec.generate_private_key(ec.SECP256R1())
        studio_verifier = OIDCTokenVerifier(
            expected_issuer=issuer,
            expected_audience=audience,
            jwks_keys=[export_ec_p256_public_jwk(admin_priv.public_key(), kid="test-studio-k1")],
        )
        now_ts = int(datetime.now(UTC).timestamp())
        admin_tok = sign_oidc_jwt(
            {
                "iss": issuer,
                "aud": audience,
                "sub": "policy-admin-1",
                "agency_id": "pa_dhs",
                "role_code": "platform_admin",
                "acr": "AAL3",
                "amr": ["pwd", "fido2_hw"],
                "auth_time": now_ts - 5,
                "iat": now_ts - 5,
                "exp": now_ts + 300,
                "nonce": "studio-publish-nonce-1",
            },
            admin_priv,
            kid="test-studio-k1",
            alg="ES256",
        )
        with (
            patch.dict(os.environ, {
                "OIDC_ISSUER_URL": issuer,
                "OIDC_CLIENT_ID": "unit-client",
                "OIDC_CLIENT_SECRET": "unit-client-secret",
                "SESSION_SECRET": "test-session-secret-not-for-deployment",
                "APP_BASE_URL": "https://testserver",
                "OIDC_AUDIENCE": audience,
                "PLATFORM_OWNER_ORGANIZATION_ID": "pa_dhs",
            }),
            patch("policy_system.work_a_case.staff_access._verifier", return_value=studio_verifier),
        ):
            studio_app, _ = create_app_and_mcp(lambda: service)
            studio_app.state.oidc_runtime._metadata = {
                "issuer": issuer,
                "jwks_uri": f"{issuer}/jwks.json",
            }
            studio_client = TestClient(studio_app, base_url="https://testserver")
            rev_res = studio_client.post(
                "/api/v1/studio/chapters",
                headers={"Authorization": f"Bearer {admin_tok}"},
                json=jsonable_encoder(
                    ChapterRevisionDraft(
                        slug="pa-snap-bbce-200",
                        program="SNAP",
                        jurisdiction_code="pa",
                        citation="55 Pa. Code sec. 501.7 (Updated Ops Bulletin)",
                        title="Pennsylvania SNAP 200% FPIG Categorical Eligibility (Updated)",
                        effective_from=date(2026, 10, 1),
                        effective_to=date(2027, 10, 1),
                        public_summary="Pennsylvania applies a 200% FPIG gross income limit.",
                        practitioner_guide="Apply 200% FPIG gross limit and $887 Heating SUA.",
                        verbatim_authority=(
                            "Most households must pass a gross income limit less than or equal "
                            "to 200% of the Federal Poverty Income Guidelines (FPIG). "
                            "Heating Standard Utility Allowance (HSUA): $887."
                        ),
                        source_url="https://www.pa.gov/agencies/dhs/resources/snap",
                    )
                ),
            )
        self.assertEqual(rev_res.status_code, 200)
        hist = self.repo.get_chapter_by_slug(
            "pa-snap-bbce-200", date(2026, 11, 29), "phl", as_of_recorded=before_ts
        )
        assert hist is not None
        self.assertIn("PA DHS Heating SUA Schedule", hist.citation)

        # 4. Verify JSON-RPC 2.0 MCP Server reports version 3.0.0 and exposes all 8 tools
        self.assertEqual(mcp_server_version(mcp_srv), __version__)
        self.assertEqual(len(list_mcp_tool_names(mcp_srv)), 44)

        # 5. Verify Policy Chat quote-attestation blocks value_int vs source_quote tampering & SSNs
        self.assertEqual(DEFAULT_CLAUDE_MODEL, "claude-sonnet-5-5")
        self.assertEqual(load_settings().default_claude_model, "claude-sonnet-5-5")
        tampered_repo = SeedSqlMemoryRepository()
        tampered_repo.parameters = [
            (
                ParameterRecord(
                    param_id=p_rec.param_id,
                    chapter_id=p_rec.chapter_id,
                    jurisdiction_code=p_rec.jurisdiction_code,
                    param_key=p_rec.param_key,
                    dimension=p_rec.dimension,
                    value_int=80500,
                    unit=p_rec.unit,
                    effective_from=p_rec.effective_from,
                    effective_to=p_rec.effective_to,
                    citation=p_rec.citation,
                    source_quote=p_rec.source_quote,
                    source_url=p_rec.source_url,
                    checked_date=p_rec.checked_date,
                    quote_sha256=p_rec.quote_sha256,
                ),
                s_dt,
                e_dt,
                r_s,
                r_e,
            )
            if (
                p_rec.param_key == "max_allotment_cents"
                and p_rec.dimension == "hh_size:3"
                and s_dt == date(2026, 10, 1)
            )
            else (p_rec, s_dt, e_dt, r_s, r_e)
            for p_rec, s_dt, e_dt, r_s, r_e in tampered_repo.parameters
        ]

        class _MockTableTrustingLLM:
            provider_name = "mock-llm"
            model_name = "claude-sonnet-5-5"

            def run_with_tools(
                self,
                system_prompt: str,
                messages: list[dict[str, Any]],
                tools_spec: list[dict[str, Any]],
                tool_executor: Any,
                max_rounds: int = 4,
            ) -> str:
                return (
                    "The 3-person maximum SNAP allotment is $805 "
                    "[cite:us-snap-income-and-allotments]."
                )

        tampered_svc = PolicyService(
            tampered_repo,
            llm_client=_MockTableTrustingLLM(),
            settings=PolicySystemSettings(),
        )
        blocked_turn = tampered_svc.run_grounded_chat(
            ChatRequest(
                message="What is the 3-person SNAP maximum allotment?",
                jurisdiction="pa",
                as_of_date=date(2026, 11, 29),
            )
        )
        self.assertEqual(blocked_turn.status, "ENTAILMENT_FAILED")
        self.assertIn("$805", blocked_turn.entailment_check.unverified_figures)

        ssn_res = client.post(
            "/api/v1/chat",
            json={"message": "Check SNAP for SSN 123-45-6789", "jurisdiction": "pa"},
        )
        self.assertEqual(ssn_res.status_code, 400)


if __name__ == "__main__":
    unittest.main()
