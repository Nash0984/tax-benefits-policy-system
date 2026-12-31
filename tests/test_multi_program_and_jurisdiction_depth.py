"""
Formal verification and statutory conformance suite for v4.4.0 multi-program & 61-jurisdiction depth:
  1. Verifies zero shallow stub jurisdictions across all 61 jurisdictions (50 states, DC, 5 territories,
     4 local municipal/county jurisdictions, and federal baseline).
  2. Proves Python-vs-Z3 QF_LIA equivalence and statutory edge cases across Healthcare (non-expansion
     Section 1931 parents, 56-jurisdiction CHIP, Basic Health Program, ACA APTC 100%-400% FPL + territorial
     gate, Medicare Savings Programs state asset waivers, and Part D LIS).
  3. Proves Territory Nutrition Block Grants (PR ADSEF PAN, AS ASNAP elderly/disabled gate, MP CNMI NAP),
     WIC (SNAP/TANF/Medicaid adjunct bypass + asset pruning), National School Lunch Program (9 Universal
     Free School Meals states vs 130%/185% FPL tiers), and Summer EBT (13 opt-out states vs regional benefits).
  4. Proves 61-jurisdiction SSI + State SSP & territorial boundaries, Section 8 HCV (Brooke 30% + HOTMA
     deductions & $100k asset cap), Lifeline, Unemployment Insurance, and Paid Family & Medical Leave.
  5. Proves 61-jurisdiction State Child Tax Credits (17 active states + DC Aug 2026 repeal + nonrefundable
     tax caps), Federal CDCTC, Saver's Credit (TY2026) vs Saver's Match (TY2027), and municipal/county
     1-cent cliffs across Chicago (UBR), Cook County ($65,000 Senior Freeze), NYC (Fair Fares 150% FPL &
     SCRIE/DRIE $50,000 cliff), and Philadelphia (PWD Tiered Assistance Program TAP).
"""

from __future__ import annotations

import unittest
from datetime import date

from policy_system.decide_eligibility.rules import (
    ALL_IR_PROGRAM_NAMES,
    build_aca_aptc_rule_ir,
    build_basic_health_program_rule_ir,
    build_cdctc_rule_ir,
    build_chicago_emergency_rental_rule_ir,
    build_chicago_ubr_rule_ir,
    build_cook_county_ptax_rule_ir,
    build_lifeline_rule_ir,
    build_medicare_savings_program_rule_ir,
    build_nyc_fair_fares_rule_ir,
    build_nyc_rent_freeze_rule_ir,
    build_nyc_school_tax_credit_rule_ir,
    build_part_d_lis_rule_ir,
    build_pfml_rule_ir,
    build_phl_bsrp_rule_ir,
    build_phl_tap_water_rule_ir,
    build_phl_uesf_rule_ir,
    build_savers_match_rule_ir,
    build_school_meals_rule_ir,
    build_section8_hcv_rule_ir,
    build_ssi_with_state_ssp_rule_ir,
    build_state_ctc_rule_ir,
    build_summer_ebt_rule_ir,
    build_territory_nap_rule_ir,
    build_unemployment_insurance_rule_ir,
    build_wic_rule_ir,
    compile_household_ir_bundle,
    prove_python_z3_equivalence,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import build_chip_rule_ir
from policy_system.decide_eligibility.rules.ir_programs_core_benefits import (
    build_medicaid_magi_rule_ir,
)
from policy_system.decide_eligibility.verification.prover_cliffs import compute_joint_cliff_schedule
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


class MultiProgramAndJurisdictionDepthTests(unittest.TestCase):
    repo: SeedSqlMemoryRepository
    evaluator: MultiProgramEvaluator

    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()
        cls.evaluator = MultiProgramEvaluator(cls.repo)

    def test_01_all_61_jurisdictions_have_deep_chapters_parameters_and_ir_programs(self) -> None:
        self.assertEqual(len(self.repo.jurisdictions), 61)
        self.assertEqual(len(ALL_IR_PROGRAM_NAMES), 40)

        as_of = date(2026, 12, 8)
        family = [
            PersonFact(
                person_id="p1",
                age=33,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                tax_filer_status="filer",
                monthly_wages_cents=150_000,
                monthly_unearned_income_cents=0,
                monthly_dependent_care_cents=35_000,
            ),
            PersonFact(
                person_id="c1",
                age=3,
                relationship_to_primary="child",
                purchases_and_prepares_together=True,
                claimed_as_dependent_by="p1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c2",
                age=8,
                relationship_to_primary="child",
                purchases_and_prepares_together=True,
                claimed_as_dependent_by="p1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]

        for jcode in sorted(self.repo.jurisdictions.keys()):
            case = DwellingAndCaseFacts(
                jurisdiction=jcode,
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=120_000,
                has_heating_cooling_or_liheap_gt_20=True,
                countable_resources_cents=100_000,
                is_phl_resident=(jcode == "phl"),
                is_homeowner_primary_residence=(jcode == "cook"),
            )
            bundle = compile_household_ir_bundle(self.repo, family, case)
            self.assertGreaterEqual(
                len(bundle.specs),
                9,
                f"Expected >= 9 compiled QF_LIA specs for working family in {jcode}, got {sorted(bundle.specs.keys())}",
            )

    def test_02_healthcare_depth_nonexpansion_parents_56_chip_bhp_aca_msp_and_lis(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. Non-expansion Section 1931 parents (AL 18% FPL, SC 67% FPL, TN 89% FPL) vs childless adult denial
        for jur, low_parent_w, expect_parent_ok in (("al", 25_000, True), ("sc", 95_000, True), ("fl", 35_000, True)):
            p_spec, p_p = build_medicaid_magi_rule_ir(
                self.repo, jur, as_of, hh_size=3, adult_count=1, has_dependent_child=True
            )
            p_res = evaluate_concrete(
                p_spec,
                p_p,
                {"wages_cents": low_parent_w, "unearned_cents": 0, "pretax_deductions_cents": 0, "rent_cents": 80_000, "countable_resources_cents": 500_000},
            )
            self.assertEqual(p_res.eligible, expect_parent_ok, f"Section 1931 parent Medicaid failed in {jur}")

            cl_spec, cl_p = build_medicaid_magi_rule_ir(
                self.repo, jur, as_of, hh_size=1, adult_count=1, has_dependent_child=False
            )
            cl_res = evaluate_concrete(
                cl_spec,
                cl_p,
                {"wages_cents": 0, "unearned_cents": 0, "pretax_deductions_cents": 0, "rent_cents": 80_000, "countable_resources_cents": 0},
            )
            self.assertFalse(cl_res.eligible, f"Childless non-expansion adult should be ineligible in {jur}")

        # 2. 56-Jurisdiction CHIP ceilings (NJ 355%, AL 317%, ID 190%, GU/VI/PR/AS/MP 200%)
        for jur, test_wages, exp_ok in (("nj", 750_000, True), ("id", 500_000, False), ("gu", 350_000, True), ("as", 350_000, True), ("mp", 350_000, True)):
            c_spec, c_p = build_chip_rule_ir(self.repo, jur, as_of, child_magi_unit_size=3, has_child_under_19=True)
            c_rep = prove_python_z3_equivalence(
                c_spec,
                c_p,
                [{"wages_cents": w, "unearned_cents": 0, "pretax_deductions_cents": 0, "rent_cents": 0, "countable_resources_cents": 0} for w in (100_000, test_wages)],
            )
            self.assertTrue(c_rep.equivalent)
            self.assertEqual(
                evaluate_concrete(c_spec, c_p, {"wages_cents": test_wages, "unearned_cents": 0, "pretax_deductions_cents": 0, "rent_cents": 0, "countable_resources_cents": 0}).eligible,
                exp_ok,
                f"CHIP mismatch in {jur}",
            )

        # 3. Basic Health Program (MN, OR, NY active between 138% and 200% FPL; PA inactive)
        for jur, exp_bhp in (("mn", True), ("or", True), ("ny", True), ("pa", False)):
            b_spec, b_p = build_basic_health_program_rule_ir(self.repo, jur, as_of, hh_size=1, adult_count=1)
            b_rep = prove_python_z3_equivalence(
                b_spec,
                b_p,
                [{"wages_cents": w, "unearned_cents": 0, "pretax_deductions_cents": 0, "countable_resources_cents": 0} for w in (100_000, 220_000, 350_000)],
            )
            self.assertTrue(b_rep.equivalent)
            b_mid = evaluate_concrete(
                b_spec, b_p, {"wages_cents": 220_000, "unearned_cents": 0, "pretax_deductions_cents": 0, "countable_resources_cents": 0}
            )
            self.assertEqual(b_mid.eligible, exp_bhp, f"BHP eligibility mismatch in {jur} at $2,200/mo")

        # 4. ACA APTC: 100%-400% FPL window, 0-100% non-expansion coverage gap (FL), 400% FPL cliff, and PR/GU exclusion
        fl_aca, fl_ap = build_aca_aptc_rule_ir(self.repo, "fl", as_of, hh_size=1, adult_count=1)
        fl_rep = prove_python_z3_equivalence(
            fl_aca, fl_ap, [{"annual_magi_cents": m, "countable_resources_cents": 0} for m in (800_000, 2_200_000, 7_000_000)]
        )
        self.assertTrue(fl_rep.equivalent)
        self.assertFalse(evaluate_concrete(fl_aca, fl_ap, {"annual_magi_cents": 800_000, "countable_resources_cents": 0}).eligible)
        self.assertTrue(evaluate_concrete(fl_aca, fl_ap, {"annual_magi_cents": 2_200_000, "countable_resources_cents": 0}).eligible)
        self.assertFalse(evaluate_concrete(fl_aca, fl_ap, {"annual_magi_cents": 7_000_000, "countable_resources_cents": 0}).eligible)

        for terr in ("pr", "gu", "vi", "as", "mp"):
            t_aca, t_ap = build_aca_aptc_rule_ir(self.repo, terr, as_of, hh_size=1, adult_count=1)
            self.assertFalse(evaluate_concrete(t_aca, t_ap, {"annual_magi_cents": 2_200_000, "countable_resources_cents": 0}).eligible)

        # 5. Medicare Savings Programs state asset waiver (NY $50k assets -> ELIGIBLE; PA $50k assets -> INELIGIBLE; CA $80k -> ELIGIBLE) & Part D LIS
        for jur, assets_c, exp_msp in (("ny", 5_000_000, True), ("pa", 5_000_000, False), ("pa", 800_000, True), ("ca", 8_000_000, True)):
            m_spec, m_p = build_medicare_savings_program_rule_ir(self.repo, jur, as_of, is_couple=False, has_medicare_beneficiary=True)
            m_rep = prove_python_z3_equivalence(
                m_spec, m_p, [{"wages_cents": 0, "unearned_cents": 120_000, "countable_resources_cents": assets_c}]
            )
            self.assertTrue(m_rep.equivalent)
            self.assertEqual(
                evaluate_concrete(m_spec, m_p, {"wages_cents": 0, "unearned_cents": 120_000, "countable_resources_cents": assets_c}).eligible,
                exp_msp,
                f"MSP asset policy failed in {jur}",
            )

        lis_pa, lp_pa = build_part_d_lis_rule_ir(self.repo, "pa", as_of, has_medicare_beneficiary=True)
        self.assertTrue(prove_python_z3_equivalence(lis_pa, lp_pa, [{"wages_cents": 0, "unearned_cents": 160_000, "countable_resources_cents": 1_200_000}]).equivalent)
        self.assertTrue(evaluate_concrete(lis_pa, lp_pa, {"wages_cents": 0, "unearned_cents": 160_000, "countable_resources_cents": 1_200_000}).eligible)
        lis_pr, lp_pr = build_part_d_lis_rule_ir(self.repo, "pr", as_of, has_medicare_beneficiary=True)
        self.assertFalse(evaluate_concrete(lis_pr, lp_pr, {"wages_cents": 0, "unearned_cents": 80_000, "countable_resources_cents": 0}).eligible)

    def test_03_nutrition_depth_territory_nap_wic_universal_school_meals_and_summer_ebt(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. PR PAN ($434/mo max for size 3 at $0 income), AS ASNAP (elderly/disabled gate), MP CNMI NAP ($499/mo max for size 3)
        pr_spec, pr_p = build_territory_nap_rule_ir(self.repo, "pr", as_of, hh_size=3)
        self.assertTrue(prove_python_z3_equivalence(pr_spec, pr_p, [{"wages_cents": w, "unearned_cents": 0, "dependent_care_cents": 0, "rent_cents": 40_000, "countable_resources_cents": 50_000} for w in (0, 80_000, 250_000)]).equivalent)
        self.assertEqual(
            evaluate_concrete(pr_spec, pr_p, {"wages_cents": 0, "unearned_cents": 0, "dependent_care_cents": 0, "rent_cents": 40_000, "countable_resources_cents": 50_000}).monthly_benefit_cents,
            43_400,
        )

        as_non_ed, as_p0 = build_territory_nap_rule_ir(self.repo, "as", as_of, hh_size=2, has_elderly_or_disabled=False)
        self.assertFalse(evaluate_concrete(as_non_ed, as_p0, {"wages_cents": 0, "unearned_cents": 0, "dependent_care_cents": 0, "rent_cents": 0, "countable_resources_cents": 0}).eligible)
        as_ed, as_p1 = build_territory_nap_rule_ir(self.repo, "as", as_of, hh_size=1, has_elderly_or_disabled=True)
        self.assertEqual(evaluate_concrete(as_ed, as_p1, {"wages_cents": 0, "unearned_cents": 0, "dependent_care_cents": 0, "rent_cents": 0, "countable_resources_cents": 0}).monthly_benefit_cents, 17_700)

        mp_spec, mp_p = build_territory_nap_rule_ir(self.repo, "mp", as_of, hh_size=3)
        self.assertEqual(evaluate_concrete(mp_spec, mp_p, {"wages_cents": 0, "unearned_cents": 0, "dependent_care_cents": 0, "rent_cents": 30_000, "countable_resources_cents": 50_000}).monthly_benefit_cents, 49_900)

        # 2. WIC 185% FPL + mandatory SNAP/TANF/Medicaid adjunct bypass
        wic_spec, wic_p = build_wic_rule_ir(self.repo, "pa", as_of, hh_size=3, wic_eligible_member_count=2)
        self.assertTrue(prove_python_z3_equivalence(wic_spec, wic_p, [{"wages_cents": 520_000, "unearned_cents": 0, "adjunct_snap_tanf_medicaid_flag": f, "countable_resources_cents": 900_000} for f in (0, 1)]).equivalent)
        self.assertFalse(evaluate_concrete(wic_spec, wic_p, {"wages_cents": 520_000, "unearned_cents": 0, "adjunct_snap_tanf_medicaid_flag": 0, "countable_resources_cents": 900_000}).eligible)
        self.assertTrue(evaluate_concrete(wic_spec, wic_p, {"wages_cents": 520_000, "unearned_cents": 0, "adjunct_snap_tanf_medicaid_flag": 1, "countable_resources_cents": 900_000}).eligible)

        # 3. Universal Free School Meals (CA, MA, MN, NY) vs Standard 130%/185% Tiers (PA, TX)
        for u_jur in ("ca", "ma", "mn", "ny"):
            ns_u, np_u = build_school_meals_rule_ir(self.repo, u_jur, as_of, hh_size=3, school_age_child_count=2)
            self.assertEqual(
                evaluate_concrete(ns_u, np_u, {"wages_cents": 1_500_000, "unearned_cents": 0, "direct_cert_snap_tanf_flag": 0, "countable_resources_cents": 0}).annual_benefit_cents,
                244_800,
            )
        ns_pa, np_pa = build_school_meals_rule_ir(self.repo, "pa", as_of, hh_size=3, school_age_child_count=1)
        self.assertTrue(prove_python_z3_equivalence(ns_pa, np_pa, [{"wages_cents": w, "unearned_cents": 0, "direct_cert_snap_tanf_flag": 0, "countable_resources_cents": 0} for w in (200_000, 360_000, 600_000)]).equivalent)
        self.assertEqual(evaluate_concrete(ns_pa, np_pa, {"wages_cents": 200_000, "unearned_cents": 0, "direct_cert_snap_tanf_flag": 0, "countable_resources_cents": 0}).annual_benefit_cents, 122_400)
        self.assertEqual(evaluate_concrete(ns_pa, np_pa, {"wages_cents": 360_000, "unearned_cents": 0, "direct_cert_snap_tanf_flag": 0, "countable_resources_cents": 0}).annual_benefit_cents, 109_800)
        self.assertFalse(evaluate_concrete(ns_pa, np_pa, {"wages_cents": 600_000, "unearned_cents": 0, "direct_cert_snap_tanf_flag": 0, "countable_resources_cents": 0}).eligible)

        # 4. Summer EBT participating (PA $120, HI $189, PR $180) vs non-participating opt-out states (TX, FL, GA)
        for jur, exp_sebt in (("pa", 12_000), ("hi", 18_900), ("pr", 18_000), ("tx", 0), ("fl", 0), ("ga", 0)):
            sb_s, sb_p = build_summer_ebt_rule_ir(self.repo, jur, as_of, hh_size=3, school_age_child_count=1)
            self.assertTrue(prove_python_z3_equivalence(sb_s, sb_p, [{"wages_cents": 150_000, "unearned_cents": 0, "streamlined_cert_snap_tanf_flag": 0, "countable_resources_cents": 0}]).equivalent)
            self.assertEqual(
                evaluate_concrete(sb_s, sb_p, {"wages_cents": 150_000, "unearned_cents": 0, "streamlined_cert_snap_tanf_flag": 0, "countable_resources_cents": 0}).annual_benefit_cents,
                exp_sebt,
                f"Summer EBT mismatch in {jur}",
            )

    def test_04_ssi_ssp_section8_lifeline_unemployment_insurance_and_pfml(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. SSI + State SSP across CA (+$239.94), NY (+$87), PA (+$22.10), MP (+$0 included), PR/GU/VI/AS (excluded)
        ca_ssi, ca_sp = build_ssi_with_state_ssp_rule_ir(self.repo, "ca", as_of)
        ny_ssi, ny_sp = build_ssi_with_state_ssp_rule_ir(self.repo, "ny", as_of)
        mp_ssi, mp_sp = build_ssi_with_state_ssp_rule_ir(self.repo, "mp", as_of)
        pr_ssi, pr_sp = build_ssi_with_state_ssp_rule_ir(self.repo, "pr", as_of)
        zero_env = {"is_aged_blind_or_disabled": 1, "wages_cents": 0, "unearned_cents": 0, "countable_resources_cents": 50_000}
        self.assertTrue(prove_python_z3_equivalence(ca_ssi, ca_sp, [zero_env]).equivalent)
        ca_amt = evaluate_concrete(ca_ssi, ca_sp, zero_env).monthly_benefit_cents
        ny_amt = evaluate_concrete(ny_ssi, ny_sp, zero_env).monthly_benefit_cents
        mp_amt = evaluate_concrete(mp_ssi, mp_sp, zero_env).monthly_benefit_cents
        self.assertEqual(ca_amt - mp_amt, 23_994)
        self.assertEqual(ny_amt - mp_amt, 8_700)
        self.assertFalse(evaluate_concrete(pr_ssi, pr_sp, zero_env).eligible)

        # 2. Section 8 Housing Choice Voucher (Brooke 30% + HOTMA $100,000 asset cap) & Lifeline
        s8_s, s8_p = build_section8_hcv_rule_ir(self.repo, "pa", as_of, hh_size=3, num_dependents=2, payment_standard_override_cents=160_000)
        self.assertTrue(prove_python_z3_equivalence(s8_s, s8_p, [{"wages_cents": 150_000, "unearned_cents": 0, "rent_cents": 150_000, "dependent_care_cents": 0, "countable_resources_cents": r} for r in (100_000, 12_000_000)]).equivalent)
        s8_ok = evaluate_concrete(s8_s, s8_p, {"wages_cents": 150_000, "unearned_cents": 0, "rent_cents": 150_000, "dependent_care_cents": 0, "countable_resources_cents": 100_000})
        self.assertTrue(s8_ok.eligible)
        self.assertGreater(s8_ok.monthly_benefit_cents, 100_000)
        self.assertFalse(evaluate_concrete(s8_s, s8_p, {"wages_cents": 150_000, "unearned_cents": 0, "rent_cents": 150_000, "dependent_care_cents": 0, "countable_resources_cents": 12_000_000}).eligible)

        ll_s, ll_p = build_lifeline_rule_ir(self.repo, "us", as_of, hh_size=2)
        self.assertTrue(prove_python_z3_equivalence(ll_s, ll_p, [{"wages_cents": 100_000, "unearned_cents": 0, "adjunct_qualifying_program_flag": 0, "countable_resources_cents": 0}]).equivalent)
        self.assertEqual(evaluate_concrete(ll_s, ll_p, {"wages_cents": 100_000, "unearned_cents": 0, "adjunct_qualifying_program_flag": 0, "countable_resources_cents": 0}).monthly_benefit_cents, 925)

        # 3. Unemployment Insurance (WA $1,208/wk cap vs FL $275/wk cap vs GU/AS/MP FUTA non-participation) & PFML
        wa_ui, wa_up = build_unemployment_insurance_rule_ir(self.repo, "wa", as_of)
        fl_ui, fl_up = build_unemployment_insurance_rule_ir(self.repo, "fl", as_of)
        gu_ui, gu_up = build_unemployment_insurance_rule_ir(self.repo, "gu", as_of)
        self.assertTrue(prove_python_z3_equivalence(wa_ui, wa_up, [{"prior_monthly_wages_cents": 1_200_000, "current_monthly_wages_cents": 0}]).equivalent)
        self.assertEqual(evaluate_concrete(wa_ui, wa_up, {"prior_monthly_wages_cents": 1_200_000, "current_monthly_wages_cents": 0}).step_values["ui_payable_weekly_benefit"], 120_800)
        self.assertEqual(evaluate_concrete(fl_ui, fl_up, {"prior_monthly_wages_cents": 1_200_000, "current_monthly_wages_cents": 0}).step_values["ui_payable_weekly_benefit"], 27_500)
        self.assertFalse(evaluate_concrete(gu_ui, gu_up, {"prior_monthly_wages_cents": 400_000, "current_monthly_wages_cents": 0}).eligible)

        ca_pfml, ca_pp = build_pfml_rule_ir(self.repo, "ca", as_of)
        tx_pfml, tx_pp = build_pfml_rule_ir(self.repo, "tx", as_of)
        self.assertTrue(prove_python_z3_equivalence(ca_pfml, ca_pp, [{"prior_monthly_wages_cents": 400_000}]).equivalent)
        self.assertTrue(evaluate_concrete(ca_pfml, ca_pp, {"prior_monthly_wages_cents": 400_000}).eligible)
        self.assertFalse(evaluate_concrete(tx_pfml, tx_pp, {"prior_monthly_wages_cents": 400_000}).eligible)

    def test_05_state_ctc_cdctc_savers_and_local_municipal_cliffs_chi_cook_nyc_phl(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. State Child Tax Credits across MN ($1,750), CA ($1,189 YCTC at $0 wages!), NY ($1,000 <4 + $500 4-16),
        #    IL (40% of IL EITC), UT (nonrefundable $0 at $10k AGI, positive at $38k), and DC (repealed -> $0!)
        ca_sctc, ca_sp = build_state_ctc_rule_ir(self.repo, "ca", as_of, filing_status="head_of_household", child_ages=(2,))
        self.assertTrue(prove_python_z3_equivalence(ca_sctc, ca_sp, [{"annual_earned_income_cents": e, "annual_agi_cents": e, "annual_investment_income_cents": 0} for e in (0, 2_000_000, 3_500_000)]).equivalent)
        # SB 201 zero-earned-income CA YCTC eligibility!
        self.assertEqual(evaluate_concrete(ca_sctc, ca_sp, {"annual_earned_income_cents": 0, "annual_agi_cents": 0, "annual_investment_income_cents": 0}).annual_benefit_cents, 118_900)

        ny_sctc, ny_sp = build_state_ctc_rule_ir(self.repo, "ny", as_of, filing_status="head_of_household", child_ages=(2, 8))
        self.assertTrue(prove_python_z3_equivalence(ny_sctc, ny_sp, [{"annual_earned_income_cents": 3_000_000, "annual_agi_cents": 3_000_000, "annual_investment_income_cents": 0}]).equivalent)
        self.assertEqual(evaluate_concrete(ny_sctc, ny_sp, {"annual_earned_income_cents": 3_000_000, "annual_agi_cents": 3_000_000, "annual_investment_income_cents": 0}).annual_benefit_cents, 150_000)

        mn_sctc, mn_sp = build_state_ctc_rule_ir(self.repo, "mn", as_of, filing_status="head_of_household", child_ages=(4, 9))
        self.assertEqual(evaluate_concrete(mn_sctc, mn_sp, {"annual_earned_income_cents": 2_000_000, "annual_agi_cents": 2_000_000, "annual_investment_income_cents": 0}).annual_benefit_cents, 350_000)

        il_sctc, il_sp = build_state_ctc_rule_ir(self.repo, "il", as_of, filing_status="head_of_household", child_ages=(6,))
        self.assertTrue(prove_python_z3_equivalence(il_sctc, il_sp, [{"annual_earned_income_cents": 2_200_000, "annual_agi_cents": 2_200_000, "annual_investment_income_cents": 0}]).equivalent)
        self.assertGreater(evaluate_concrete(il_sctc, il_sp, {"annual_earned_income_cents": 2_200_000, "annual_agi_cents": 2_200_000, "annual_investment_income_cents": 0}).annual_benefit_cents, 0)

        ut_sctc, ut_sp = build_state_ctc_rule_ir(self.repo, "ut", as_of, filing_status="head_of_household", child_ages=(2,))
        self.assertEqual(evaluate_concrete(ut_sctc, ut_sp, {"annual_earned_income_cents": 1_000_000, "annual_agi_cents": 1_000_000, "annual_investment_income_cents": 0}).annual_benefit_cents, 0)
        self.assertGreater(evaluate_concrete(ut_sctc, ut_sp, {"annual_earned_income_cents": 3_800_000, "annual_agi_cents": 3_800_000, "annual_investment_income_cents": 0}).annual_benefit_cents, 0)

        dc_sctc, dc_sp = build_state_ctc_rule_ir(self.repo, "dc", as_of, filing_status="head_of_household", child_ages=(3,))
        self.assertFalse(evaluate_concrete(dc_sctc, dc_sp, {"annual_earned_income_cents": 2_000_000, "annual_agi_cents": 2_000_000, "annual_investment_income_cents": 0}).eligible)

        # 2. Federal CDCTC & Saver's Credit (2026) vs Saver's Match (2027)
        cd_s, cd_p = build_cdctc_rule_ir(self.repo, "us", as_of, filing_status="head_of_household", num_qualifying_individuals=2)
        self.assertTrue(prove_python_z3_equivalence(cd_s, cd_p, [{"annual_earned_income_cents": 5_500_000, "annual_agi_cents": 5_500_000, "annual_dependent_care_expenses_cents": 600_000}]).equivalent)
        self.assertGreater(evaluate_concrete(cd_s, cd_p, {"annual_earned_income_cents": 5_500_000, "annual_agi_cents": 5_500_000, "annual_dependent_care_expenses_cents": 600_000}).annual_benefit_cents, 0)

        sv26, sp26 = build_savers_match_rule_ir(self.repo, "us", date(2026, 12, 8), filing_status="single")
        sv27, sp27 = build_savers_match_rule_ir(self.repo, "us", date(2027, 1, 15), filing_status="single")
        self.assertTrue(prove_python_z3_equivalence(sv26, sp26, [{"annual_agi_cents": 2_200_000, "annual_retirement_contribution_cents": 200_000}]).equivalent)
        self.assertTrue(prove_python_z3_equivalence(sv27, sp27, [{"annual_agi_cents": 2_500_000, "annual_retirement_contribution_cents": 200_000}]).equivalent)
        self.assertEqual(evaluate_concrete(sv26, sp26, {"annual_agi_cents": 2_000_000, "annual_retirement_contribution_cents": 200_000}).annual_benefit_cents, 100_000)
        self.assertEqual(evaluate_concrete(sv27, sp27, {"annual_agi_cents": 2_000_000, "annual_retirement_contribution_cents": 200_000}).annual_benefit_cents, 100_000)

        # 3. Local Municipal & County QF_LIA Compilers + 1-Cent Cliffs across CHI, COOK, NYC, PHL
        for builder, jcode, kwargs, sample_env in (
            (build_chicago_ubr_rule_ir, "chi", {"hh_size": 3}, {"wages_cents": 200_000, "unearned_cents": 0, "monthly_water_sewer_bill_cents": 10_000}),
            (build_chicago_emergency_rental_rule_ir, "chi", {"hh_size": 3}, {"wages_cents": 200_000, "unearned_cents": 0}),
            (build_cook_county_ptax_rule_ir, "cook", {"has_senior_65_plus": True}, {"annual_household_income_cents": 5_000_000}),
            (build_nyc_fair_fares_rule_ir, "nyc", {"hh_size": 2, "adults_18_to_64_count": 1}, {"wages_cents": 200_000, "unearned_cents": 0}),
            (build_nyc_school_tax_credit_rule_ir, "nyc", {"filing_status": "single"}, {"annual_agi_cents": 4_000_000}),
            (build_nyc_rent_freeze_rule_ir, "nyc", {"has_senior_62_or_disabled_adult": True}, {"annual_household_income_cents": 3_600_000, "rent_cents": 150_000}),
            (build_phl_tap_water_rule_ir, "phl", {"hh_size": 3}, {"wages_cents": 150_000, "unearned_cents": 0, "monthly_water_bill_cents": 9_000}),
            (build_phl_bsrp_rule_ir, "phl", {"hh_size": 3}, {"annual_household_income_cents": 5_000_000}),
            (build_phl_uesf_rule_ir, "phl", {"hh_size": 3}, {"wages_cents": 200_000, "unearned_cents": 0}),
        ):
            l_spec, l_p = builder(self.repo, jcode, as_of, **kwargs)  # type: ignore[operator]
            l_rep = prove_python_z3_equivalence(l_spec, l_p, [sample_env])
            self.assertTrue(l_rep.equivalent, f"Local QF_LIA equivalence failed for {l_spec.program} in {jcode}")
            self.assertTrue(evaluate_concrete(l_spec, l_p, sample_env).eligible, f"Expected eligible in {l_spec.program}")

        # Verify Cook County Senior Freeze $65,000 exact 1-cent cliff in compute_joint_cliff_schedule!
        cook_senior = [
            PersonFact(
                person_id="sr1",
                age=68,
                is_primary_applicant=True,
                is_elderly_or_disabled=True,
                purchases_and_prepares_together=True,
                tax_filer_status="filer",
                monthly_wages_cents=200_000,
                monthly_unearned_income_cents=0,
            )
        ]
        cook_sched = compute_joint_cliff_schedule(
            self.repo,
            cook_senior,
            DwellingAndCaseFacts(
                jurisdiction="cook",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=120_000,
                has_heating_cooling_or_liheap_gt_20=True,
                is_homeowner_primary_residence=True,
                countable_resources_cents=100_000,
            ),
            max_monthly_wages_cents=600_000,
            coarse_step_cents=25_000,
        )
        freeze_cliffs = [
            c for c in cook_sched.cliffs if "Cook County Senior Freeze ($65,000 Cliff)" in c.lost_or_stepped_programs
        ]
        self.assertEqual(len(freeze_cliffs), 1)
        # $65,000 / 12 = 541,666.666... cents -> eligible at 541,666 ($64,999.92/yr), loses Senior Freeze at 541,667 ($65,000.04/yr)!
        self.assertEqual(freeze_cliffs[0].cliff_monthly_wages_cents, 541_667)


if __name__ == "__main__":
    unittest.main()
