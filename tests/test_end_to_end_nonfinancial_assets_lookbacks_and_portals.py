"""
End-to-End Statutory & Operational Verification Suite for v4.4.0:
  1. Mixed-status households (7 CFR 273.11(c)(2) pro-rata vs (c)(1) IPV vs (d) student), PRWORA 5-year
     waiting bar, 40-quarter / LPR-child exemptions, 7 CFR 273.5(b) student work/work-study exemptions,
     7 CFR 273.24 & P.L. 119-21 ABAWD 3-in-36 clock, SSN/ITIN tax-credit gating, and 54-jurisdiction TANF clocks.
  2. Pregnancy & postpartum PersonFact rules: 42 CFR 435.603(b) unborn MAGI household sizing, 25-state
     CHIP FCEP unborn-child prenatal coverage, 38/32-state ICHIA waivers, 49-state+DC+VI 12-month
     continuous postpartum Medicaid vs Arkansas 2-month boundary, and 7 CFR 246.7(c) WIC categorical gates.
  3. Raw vehicles, checking/savings, 401(k)/IRA, burial/life/ABLE accounts, and 26 U.S.C. 6409 12-month
     tax-refund shields compiled per program & state across SNAP, SSI, TANF, MSP/LIS, Section 8 HOTMA, and CCDF.
  4. 4-quarter regular + Alternate Base Period UI & PFML worksheets + separation/leave gates, CMS
     45 CFR 147.102 age-rated SLCSP (capped at 3 children <21) + employer MEC affordability, Section 8
     ZIP SAFMR payment standards + utility allowances, and 61-jurisdiction multi-bracket State PIT caps.
  5. Non-submitting 61-jurisdiction pre-filled state portal application packets (PA COMPASS, CA BenefitsCal,
     TX Your Texas Benefits, NYC ACCESS HRA, IL ABE, MD myMDTHINK) stamped "Calculation is not authorization",
     and mid-year certification lifecycle / change-reporting triggers via Python, FastAPI, and MCP JSON-RPC 2.0.
"""

from __future__ import annotations

import unittest
from datetime import date

from fastapi.testclient import TestClient
from mcp_test_client import call_mcp_tool, mcp_server_version

from policy_system.check_documents.portal_packets import (
    LEGAL_BOUNDARY_STAMP,
    build_prefilled_portal_packet,
    list_supported_portals,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.change_reporting import (
    evaluate_certification_lifecycle_and_reporting,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.healthcare_ir import build_aca_aptc_rule_ir
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.decide_eligibility.rules.housing_and_work_ir import (
    build_pfml_rule_ir,
    build_section8_hcv_rule_ir,
    build_unemployment_insurance_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.ir_z3 import prove_python_z3_equivalence
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    FinancialAccountAsset,
    VehicleAsset,
    compile_program_countable_resources,
)
from policy_system.decide_eligibility.rules.state_income_tax_ir import (
    build_state_income_tax_rule_ir,
)
from policy_system.decide_eligibility.rules.tax_and_local_ir import build_state_ctc_rule_ir
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


class EndToEndStatutoryAndOperationalDepthTests(unittest.TestCase):
    repo: SeedSqlMemoryRepository
    evaluator: MultiProgramEvaluator

    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()
        cls.evaluator = MultiProgramEvaluator(cls.repo)

    def _base_case(self, jurisdiction: str = "pa", **kwargs: object) -> DwellingAndCaseFacts:
        payload: dict[str, object] = {
            "jurisdiction": jurisdiction,
            "as_of_date": date(2026, 12, 8),
            "monthly_rent_or_mortgage_cents": 120_000,
            "has_heating_cooling_or_liheap_gt_20": True,
            "utility_allowance_tier": "hcsua",
        }
        payload.update(kwargs)
        return DwellingAndCaseFacts(**payload)  # type: ignore[arg-type]

    def test_01_mixed_status_prorata_vs_ipv_vs_student_abawd_tanf_clocks_and_itin_gates(self) -> None:
        # 1. Mixed-status household: undocumented parent ($2,400/mo) + 2 citizen children ($1,200 rent)
        #    Under 7 CFR 273.11(c)(2), N_elig = 2, N_pro = 1 -> 2/3 of parent wages ($1,600) & 2/3 of rent ($800) count!
        undoc_parent = PersonFact(
            person_id="p1",
            age=33,
            is_primary_applicant=True,
            immigration_status="undocumented",
            has_valid_ssn_or_itin_for_tax="itin",
            monthly_wages_cents=240_000,
            monthly_unearned_income_cents=0,
        )
        kid1 = PersonFact(
            person_id="c1",
            age=7,
            parent_ids=["p1"],
            months_in_home=12,
            immigration_status="citizen_or_national",
            has_valid_ssn_or_itin_for_tax="ssn",
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
        )
        kid2 = PersonFact(
            person_id="c2",
            age=4,
            parent_ids=["p1"],
            months_in_home=12,
            immigration_status="citizen_or_national",
            has_valid_ssn_or_itin_for_tax="ssn",
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
        )
        ev_mixed = self.evaluator.evaluate_all([undoc_parent, kid1, kid2], self._base_case("pa"))
        by_prog = {r.program: r for r in ev_mixed.results}
        snap_mixed = by_prog["SNAP"]
        self.assertEqual(snap_mixed.status, "ELIGIBLE")
        ws_map = {w.step: w.amount_cents for w in snap_mixed.worksheet}
        self.assertEqual(ws_map["gross_income"], 160_000)  # 2/3 of $2,400 = $1,600.00!
        self.assertEqual(ws_map["mixed_status_prorated_share_bps"], 6666)

        # ITIN parent is barred from Federal EITC under 26 U.S.C. sec. 32(m), while SSN citizen kids still get CTC/ACTC!
        self.assertEqual(by_prog["EITC"].status, "INELIGIBLE")
        self.assertIn("32(m)", " ".join(by_prog["EITC"].citations))
        self.assertEqual(by_prog["Additional Child Tax Credit"].status, "ELIGIBLE")
        self.assertGreater(by_prog["Additional Child Tax Credit"].annual_amount_cents, 0)

        # Compare against IPV-sanctioned citizen parent under 7 CFR 273.11(c)(1): 100% of $2,400 wages counted!
        ipv_parent = undoc_parent.model_copy(
            update={
                "immigration_status": "citizen_or_national",
                "has_valid_ssn_or_itin_for_tax": "ssn",
                "has_snap_ipv_or_work_sanction": True,
            }
        )
        ev_ipv = self.evaluator.evaluate_all([ipv_parent, kid1, kid2], self._base_case("pa"))
        snap_ipv = next(r for r in ev_ipv.results if r.program == "SNAP")
        ipv_ws = {w.step: w.amount_cents for w in snap_ipv.worksheet}
        self.assertEqual(ipv_ws["gross_income"], 240_000)
        self.assertLess(snap_ipv.monthly_amount_cents, snap_mixed.monthly_amount_cents)

        # 2. LPR 5-year bar: LPR child <18 is exempt immediately under 8 U.S.C. 1612(a)(2)(J),
        #    while LPR adult at 24 months without 40 quarters is barred (and eligible once 40 quarters = True)
        lpr_adult_24m = PersonFact(
            person_id="a1",
            age=29,
            is_primary_applicant=True,
            immigration_status="lpr",
            months_in_qualified_status=24,
            monthly_wages_cents=80_000,
            monthly_unearned_income_cents=0,
        )
        ev_lpr_barred = self.evaluator.evaluate_all([lpr_adult_24m], self._base_case("pa"))
        self.assertEqual(next(r for r in ev_lpr_barred.results if r.program == "SNAP").status, "INELIGIBLE")

        lpr_adult_40q = lpr_adult_24m.model_copy(update={"has_40_qualifying_quarters": True})
        ev_lpr_40q = self.evaluator.evaluate_all([lpr_adult_40q], self._base_case("pa"))
        self.assertEqual(next(r for r in ev_lpr_40q.results if r.program == "SNAP").status, "ELIGIBLE")

        # 3. Higher-ed student (7 CFR 273.5): ineligible at 10 hrs/wk without exemption, eligible at 20 hrs/wk or work-study
        stu_inelig = PersonFact(
            person_id="s1",
            age=21,
            is_primary_applicant=True,
            is_higher_ed_half_time_or_more=True,
            weekly_paid_work_hours=10,
            monthly_wages_cents=60_000,
            monthly_unearned_income_cents=0,
        )
        self.assertEqual(
            next(r for r in self.evaluator.evaluate_all([stu_inelig], self._base_case("pa")).results if r.program == "SNAP").status,
            "INELIGIBLE",
        )
        stu_ws = stu_inelig.model_copy(update={"participates_in_work_study": True})
        self.assertEqual(
            next(r for r in self.evaluator.evaluate_all([stu_ws], self._base_case("pa")).results if r.program == "SNAP").status,
            "ELIGIBLE",
        )

        # 4. ABAWD 3-in-36 clock (ages 18-64 under P.L. 119-21): 3 months used & 20 hrs/mo -> INELIGIBLE; 80 hrs/mo -> ELIGIBLE
        abawd_expired = PersonFact(
            person_id="ab1",
            age=52,
            is_primary_applicant=True,
            abawd_countable_months_used_in_36=3,
            monthly_work_or_training_hours=20,
            monthly_wages_cents=20_000,
            monthly_unearned_income_cents=0,
        )
        self.assertEqual(
            next(r for r in self.evaluator.evaluate_all([abawd_expired], self._base_case("pa")).results if r.program == "SNAP").status,
            "INELIGIBLE",
        )
        abawd_working = abawd_expired.model_copy(update={"monthly_work_or_training_hours": 80})
        self.assertEqual(
            next(r for r in self.evaluator.evaluate_all([abawd_working], self._base_case("pa")).results if r.program == "SNAP").status,
            "ELIGIBLE",
        )

        # 5. State TANF clocks: PA 60-mo timeout terminates grant (unless hardship waiver), AZ 12-mo transitions to child-only, DC unlimited!
        tanf_parent_60 = PersonFact(
            person_id="tp1",
            age=30,
            is_primary_applicant=True,
            tanf_months_received_lifetime=60,
            tanf_months_received_periodic=60,
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
        )
        tanf_child = kid2.model_copy(update={"parent_ids": ["tp1"]})
        pa_tanf_out = next(r for r in self.evaluator.evaluate_all([tanf_parent_60, tanf_child], self._base_case("pa")).results if r.program == "TANF")
        self.assertEqual(pa_tanf_out.status, "INELIGIBLE")

        pa_tanf_waiver = next(
            r
            for r in self.evaluator.evaluate_all(
                [tanf_parent_60.model_copy(update={"has_tanf_hardship_or_dv_waiver": True}), tanf_child],
                self._base_case("pa"),
            ).results
            if r.program == "TANF"
        )
        self.assertEqual(pa_tanf_waiver.status, "ELIGIBLE")

        az_tanf_child_only = next(
            r
            for r in self.evaluator.evaluate_all(
                [tanf_parent_60.model_copy(update={"tanf_months_received_lifetime": 14, "tanf_months_received_periodic": 14}), tanf_child],
                self._base_case("az"),
            ).results
            if r.program == "TANF"
        )
        self.assertEqual(az_tanf_child_only.status, "ELIGIBLE")

        dc_tanf_unlim = next(
            r
            for r in self.evaluator.evaluate_all([tanf_parent_60, tanf_child], self._base_case("dc")).results
            if r.program == "TANF"
        )
        self.assertEqual(dc_tanf_unlim.status, "ELIGIBLE")

    def test_02_pregnancy_unborn_magi_sizing_25_state_fcep_ichia_and_postpartum_continuity(self) -> None:
        # 1. Pregnant applicant expecting twins: MAGI household size = 1 + 2 = 3 under 42 CFR 435.603(b), WIC eligible!
        preg_twins = PersonFact(
            person_id="m1",
            age=27,
            is_primary_applicant=True,
            is_pregnant=True,
            expected_babies_count=2,
            monthly_wages_cents=320_000,
            monthly_unearned_income_cents=0,
        )
        units = partition_household_units([preg_twins])
        self.assertEqual(units.primary_magi_effective_size, 3)

        # In Texas (non-expansion adult Medicaid = 0%, pregnancy Medicaid = 198% FPL), $3,200/mo for size 3 (~144% FPL) is ELIGIBLE!
        tx_ev = {r.program: r for r in self.evaluator.evaluate_all([preg_twins], self._base_case("tx")).results}
        self.assertEqual(tx_ev["Medicaid"].status, "ELIGIBLE")
        self.assertEqual(tx_ev["WIC"].status, "ELIGIBLE")

        # 2. Undocumented pregnant mother: TX activates FCEP unborn-child CHIP (up to 207% FPL), PA denies full-scope Medicaid/CHIP
        undoc_preg = preg_twins.model_copy(update={"immigration_status": "undocumented", "expected_babies_count": 1, "monthly_wages_cents": 250_000})
        tx_fcep = {r.program: r for r in self.evaluator.evaluate_all([undoc_preg], self._base_case("tx")).results}
        self.assertEqual(tx_fcep["Medicaid"].status, "INELIGIBLE")
        self.assertEqual(tx_fcep["CHIP"].status, "ELIGIBLE")
        self.assertIn("42 CFR sec. 457.10", tx_fcep["CHIP"].citations)
        self.assertEqual(tx_fcep["WIC"].status, "ELIGIBLE")

        pa_no_fcep = {r.program: r for r in self.evaluator.evaluate_all([undoc_preg], self._base_case("pa")).results}
        self.assertEqual(pa_no_fcep["Medicaid"].status, "INELIGIBLE")
        self.assertEqual(pa_no_fcep["CHIP"].status, "INELIGIBLE")

        # 3. ICHIA waiver: newly arrived LPR pregnant woman (12 mos in status) gets full-scope Medicaid in PA (ICHIA=1)
        lpr_preg_12m = undoc_preg.model_copy(update={"immigration_status": "lpr", "months_in_qualified_status": 12})
        pa_ichia = {r.program: r for r in self.evaluator.evaluate_all([lpr_preg_12m], self._base_case("pa")).results}
        self.assertEqual(pa_ichia["Medicaid"].status, "ELIGIBLE")

        # 4. Continuous postpartum Medicaid (42 U.S.C. 1396a(e)(16)):
        #    At 8 months postpartum with $5,500/mo wages, PA (12-mo) protects Medicaid, whereas AR (2-mo) does not!
        pp_mom = PersonFact(
            person_id="pp1",
            age=30,
            is_primary_applicant=True,
            is_pregnant=False,
            months_postpartum=8,
            was_enrolled_in_medicaid_during_pregnancy=True,
            is_breastfeeding=True,
            monthly_wages_cents=550_000,
            monthly_unearned_income_cents=0,
        )
        pa_pp = {r.program: r for r in self.evaluator.evaluate_all([pp_mom], self._base_case("pa")).results}
        self.assertEqual(pa_pp["Medicaid"].status, "ELIGIBLE")
        self.assertEqual(pa_pp["ACA Marketplace and Premium Tax Credit"].status, "INELIGIBLE")

        ar_pp = {r.program: r for r in self.evaluator.evaluate_all([pp_mom], self._base_case("ar")).results}
        self.assertEqual(ar_pp["Medicaid"].status, "INELIGIBLE")

    def test_03_raw_vehicles_bank_accounts_retirement_able_burial_and_refund_shields(self) -> None:
        adult = PersonFact(
            person_id="p1",
            age=35,
            is_primary_applicant=True,
            monthly_wages_cents=160_000,
            monthly_unearned_income_cents=0,
        )
        vehicles = [
            VehicleAsset(vehicle_id="car1", fair_market_value_cents=1_800_000, amount_owed_cents=500_000, is_licensed=True),
        ]
        accounts = [
            FinancialAccountAsset(account_id="chk1", account_type="checking", balance_cents=250_000),
            FinancialAccountAsset(account_id="ret1", account_type="retirement_401k_ira_pension", balance_cents=4_800_000, is_in_periodic_payout_status=True),
            FinancialAccountAsset(account_id="able1", account_type="able_account", balance_cents=3_500_000),
            FinancialAccountAsset(account_id="bur1", account_type="burial_fund", balance_cents=140_000),
            FinancialAccountAsset(account_id="life1", account_type="life_insurance", balance_cents=80_000, life_insurance_face_value_cents=120_000),
        ]

        # 1. TX SNAP ($5,000 cap, $15,000 1st car FMV exemption): $2,500 checking - $1,500 refund shield = $1,000 + $3,000 car excess = $4,000 <= $5,000!
        tx_case = self._base_case(
            "tx",
            vehicles=vehicles,
            financial_accounts=accounts,
            federal_tax_refund_cents=150_000,
            months_since_tax_refund_receipt=4,
        )
        tx_snap = next(r for r in self.evaluator.evaluate_all([adult], tx_case).results if r.program == "SNAP")
        self.assertEqual(tx_snap.status, "ELIGIBLE")
        tx_ws = {w.step: w.amount_cents for w in tx_snap.worksheet}
        self.assertEqual(tx_ws["compiled_countable_resources"], 400_000)

        # 2. IN SNAP (non-BBCE $3,000 asset cap, federal $4,650 car FMV floor): $18,000 - $4,650 = $13,350 > $3,000 -> INELIGIBLE,
        #    until car is marked exempt_use="disabled_transport" -> countable car = $0, total = $1,000 <= $3,000 -> ELIGIBLE!
        in_case = tx_case.model_copy(update={"jurisdiction": "in"})
        self.assertEqual(next(r for r in self.evaluator.evaluate_all([adult], in_case).results if r.program == "SNAP").status, "INELIGIBLE")

        in_exempt_car = in_case.model_copy(
            update={"vehicles": [vehicles[0].model_copy(update={"exempt_use": "disabled_transport"})]}
        )
        self.assertEqual(next(r for r in self.evaluator.evaluate_all([adult], in_exempt_car).results if r.program == "SNAP").status, "ELIGIBLE")

        # 3. SSI resource compilation: 1 vehicle 100% excluded ($0), $35k ABLE excluded (<=$100k), $1,200 face life insurance
        #    excluded (<=$1,500) and offsets $1,500 burial cap to $300 -> $1,100 countable burial + $1,000 checking = $2,100
        ssi_led = compile_program_countable_resources(
            self.repo,
            "SSI",
            "pa",
            date(2026, 12, 8),
            [adult],
            vehicles=vehicles,
            financial_accounts=accounts,
            federal_tax_refund_cents=150_000,
            months_since_tax_refund_receipt=4,
        )
        self.assertEqual(ssi_led.countable_vehicle_cents, 0)
        self.assertEqual(ssi_led.excluded_able_cents, 3_500_000)
        self.assertEqual(ssi_led.countable_resources_cents, 210_000)

        # 4. Section 8 HOTMA: $60,000 checking generates 0.45% passbook imputed income ($270/yr) and remains <= $100,000 cap
        s8_led = compile_program_countable_resources(
            self.repo,
            "Section 8 Housing Choice Voucher",
            "pa",
            date(2026, 12, 8),
            [adult],
            vehicles=vehicles,
            financial_accounts=[
                FinancialAccountAsset(account_id="chk_big", account_type="checking", balance_cents=6_000_000),
                accounts[1],  # $48k retirement excluded by HOTMA!
            ],
        )
        self.assertEqual(s8_led.countable_resources_cents, 6_000_000)
        self.assertEqual(s8_led.hotma_annual_imputed_asset_income_cents, 27_000)

    def test_04_quarterly_ui_pfml_cms_aca_age_curves_mec_safmr_and_state_pit_z3_equivalence(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. 4-Quarter Regular + Alternate Base Period UI & PFML + Z3 equivalence
        pa_ui_q, pa_ui_p = build_unemployment_insurance_rule_ir(
            self.repo, "pa", as_of, job_separation_reason="lack_of_work_layoff", use_quarterly_base_period=True
        )
        abp_env = {
            "base_period_q1_wages_cents": 0,
            "base_period_q2_wages_cents": 0,
            "base_period_q3_wages_cents": 100_000,
            "base_period_q4_wages_cents": 150_000,
            "alternate_base_period_recent_quarter_wages_cents": 450_000,
            "current_monthly_wages_cents": 40_000,
        }
        self.assertTrue(prove_python_z3_equivalence(pa_ui_q, pa_ui_p, [abp_env]).equivalent)
        ui_conc = evaluate_concrete(pa_ui_q, pa_ui_p, abp_env)
        self.assertTrue(ui_conc.eligible)
        self.assertEqual(ui_conc.step_values["ui_regular_bp_total"], 250_000)
        self.assertEqual(ui_conc.step_values["ui_effective_bp_total"], 700_000)  # Alternate Base Period activated!

        pa_ui_quit, pa_ui_qp = build_unemployment_insurance_rule_ir(
            self.repo, "pa", as_of, job_separation_reason="voluntary_quit_without_good_cause", use_quarterly_base_period=True
        )
        self.assertFalse(evaluate_concrete(pa_ui_quit, pa_ui_qp, abp_env).eligible)

        ca_pfml_q, ca_pfml_p = build_pfml_rule_ir(
            self.repo, "ca", as_of, qualifying_leave_reason="bonding_new_child", use_quarterly_base_period=True
        )
        pfml_env = {k: v for k, v in abp_env.items() if k != "current_monthly_wages_cents"}
        self.assertTrue(prove_python_z3_equivalence(ca_pfml_q, ca_pfml_p, [pfml_env]).equivalent)
        self.assertTrue(evaluate_concrete(ca_pfml_q, ca_pfml_p, pfml_env).eligible)
        # A program that has not started pays nothing: Maryland's FAMLI benefits begin January 1,
        # 2028 (Maryland Department of Labor).
        md_pfml_q, md_pfml_p = build_pfml_rule_ir(
            self.repo, "md", as_of, qualifying_leave_reason="bonding_new_child", use_quarterly_base_period=True
        )
        self.assertTrue(prove_python_z3_equivalence(md_pfml_q, md_pfml_p, [pfml_env]).equivalent)
        self.assertFalse(evaluate_concrete(md_pfml_q, md_pfml_p, pfml_env).eligible)

        # 2. CMS 45 CFR 147.102 ACA Age Curves (PA 3:1 age curve vs NY 1.000 community rating, 3-child-<21 cap, Employer MEC)
        pa_24, pa_24p = build_aca_aptc_rule_ir(
            self.repo, "pa", as_of, 1, adult_count=1, adult_ages=(24,), rating_area_age21_slcsp_monthly_cents=40_000
        )
        pa_62, pa_62p = build_aca_aptc_rule_ir(
            self.repo, "pa", as_of, 1, adult_count=1, adult_ages=(62,), rating_area_age21_slcsp_monthly_cents=40_000
        )
        ny_24, ny_24p = build_aca_aptc_rule_ir(
            self.repo, "ny", as_of, 1, adult_count=1, adult_ages=(24,), rating_area_age21_slcsp_monthly_cents=65_000
        )
        ny_62, ny_62p = build_aca_aptc_rule_ir(
            self.repo, "ny", as_of, 1, adult_count=1, adult_ages=(62,), rating_area_age21_slcsp_monthly_cents=65_000
        )
        self.assertEqual(pa_24p[("aca_adults_slcsp_annual_cents", "resolved")], 40_000 * 12)
        self.assertEqual(pa_62p[("aca_adults_slcsp_annual_cents", "resolved")], ((40_000 * 2873) // 1000) * 12)
        self.assertEqual(ny_24p[("aca_adults_slcsp_annual_cents", "resolved")], ny_62p[("aca_adults_slcsp_annual_cents", "resolved")])

        # 3-child-under-21 rating cap (45 CFR 147.102(c)(1)): 5 children have same SLCSP as 3 oldest children!
        _, p_3kids = build_aca_aptc_rule_ir(
            self.repo, "pa", as_of, 5, adult_count=2, child_count=3, adult_ages=(38, 36), child_ages=(16, 13, 10), rating_area_age21_slcsp_monthly_cents=40_000
        )
        _, p_5kids = build_aca_aptc_rule_ir(
            self.repo, "pa", as_of, 7, adult_count=2, child_count=5, adult_ages=(38, 36), child_ages=(16, 13, 10, 7, 4), rating_area_age21_slcsp_monthly_cents=40_000
        )
        self.assertEqual(p_3kids[("aca_children_slcsp_annual_cents", "resolved")], p_5kids[("aca_children_slcsp_annual_cents", "resolved")])

        # Employer MEC affordability (26 U.S.C. 36B(c)(2)(C)): 2026 threshold = 9.96% -> at $40,000 MAGI, $150/mo ($1,800/yr) is affordable (bars APTC), $400/mo ($4,800/yr) is unaffordable (allows APTC)!
        aca_aff, p_aff = build_aca_aptc_rule_ir(
            self.repo,
            "pa",
            as_of,
            1,
            adult_count=1,
            adult_ages=(55,),
            rating_area_age21_slcsp_monthly_cents=45_000,
            has_employer_mec_offer=True,
            lowest_employer_self_only_monthly_premium_cents=15_000,
        )
        aca_unaff, p_unaff = build_aca_aptc_rule_ir(
            self.repo,
            "pa",
            as_of,
            1,
            adult_count=1,
            adult_ages=(55,),
            rating_area_age21_slcsp_monthly_cents=45_000,
            has_employer_mec_offer=True,
            lowest_employer_self_only_monthly_premium_cents=40_000,
        )
        self.assertTrue(prove_python_z3_equivalence(aca_unaff, p_unaff, [{"annual_magi_cents": 4_000_000, "countable_resources_cents": 0}]).equivalent)
        self.assertFalse(evaluate_concrete(aca_aff, p_aff, {"annual_magi_cents": 4_000_000, "countable_resources_cents": 0}).eligible)
        self.assertTrue(evaluate_concrete(aca_unaff, p_unaff, {"annual_magi_cents": 4_000_000, "countable_resources_cents": 0}).eligible)

        # 3. Section 8 ZIP SAFMR ($2,000) * 110% PHA standard ($2,200) + $200 PHA utility allowance
        s8_hi, p_s8_hi = build_section8_hcv_rule_ir(
            self.repo,
            "pa",
            as_of,
            3,
            num_dependents=2,
            pha_zip_safmr_monthly_cents=200_000,
            pha_payment_standard_pct_of_fmr=110,
            pha_utility_allowance_monthly_cents=20_000,
        )
        s8_lo, p_s8_lo = build_section8_hcv_rule_ir(
            self.repo,
            "pa",
            as_of,
            3,
            num_dependents=2,
            pha_zip_safmr_monthly_cents=200_000,
            pha_payment_standard_pct_of_fmr=90,
            pha_utility_allowance_monthly_cents=20_000,
        )
        s8_env = {"wages_cents": 180_000, "unearned_cents": 0, "rent_cents": 195_000, "dependent_care_cents": 0, "countable_resources_cents": 50_000}
        self.assertGreater(
            evaluate_concrete(s8_hi, p_s8_hi, s8_env).monthly_benefit_cents,
            evaluate_concrete(s8_lo, p_s8_lo, s8_env).monthly_benefit_cents,
        )

        # 4. Multi-bracket State Individual Income Tax Z3 equivalence & exact nonrefundable credit capping
        # California at $45,000: $434.73 of tax on $33,200 (2026 schedule, $11,800 head of
        # household deduction) is less than its $158 personal and $491 dependent credits (FTB
        # Tax News, October 2026, 2026 indexed amounts), so no tax is owed.
        for st_code, expected_pos in (("ca", False), ("mo", True), ("sc", True), ("pa", True), ("ut", True), ("tx", False), ("wa", False)):
            pit_s, pit_p = build_state_income_tax_rule_ir(
                self.repo, st_code, as_of, filing_status="head_of_household", num_dependents=1
            )
            eq = prove_python_z3_equivalence(pit_s, pit_p, [{"annual_agi_cents": a} for a in (1_000_000, 4_500_000, 9_500_000)])
            self.assertTrue(eq.equivalent, f"State PIT Z3 equivalence failed for {st_code}")
            res_45k = evaluate_concrete(pit_s, pit_p, {"annual_agi_cents": 4_500_000})
            self.assertEqual(res_45k.eligible, expected_pos, f"Unexpected State PIT status at $45k in {st_code}")

        # Verify AZ nonrefundable State CTC ($100/child <17) is capped at $0 when AGI ($15,000) <= HoH std deduction ($24,150) + $100 credit!
        az_ctc, az_p = build_state_ctc_rule_ir(self.repo, "az", as_of, filing_status="head_of_household", child_ages=(8,))
        self.assertEqual(
            evaluate_concrete(az_ctc, az_p, {"annual_earned_income_cents": 1_500_000, "annual_agi_cents": 1_500_000, "annual_investment_income_cents": 0}).annual_benefit_cents,
            0,
        )
        self.assertEqual(
            evaluate_concrete(az_ctc, az_p, {"annual_earned_income_cents": 4_200_000, "annual_agi_cents": 4_200_000, "annual_investment_income_cents": 0}).annual_benefit_cents,
            10_000,
        )

    def test_05_61_jurisdiction_portal_packets_and_lifecycle_change_reporting_via_rest_and_mcp(self) -> None:
        portals = list_supported_portals()
        self.assertEqual(len(portals), 61)
        by_code = {p.jurisdiction_code: p for p in portals}
        self.assertEqual(by_code["pa"].portal_name, "PA COMPASS")
        self.assertEqual(by_code["ca"].portal_name, "BenefitsCal")
        self.assertEqual(by_code["tx"].portal_name, "Your Texas Benefits")
        self.assertEqual(by_code["nyc"].portal_name, "NYC ACCESS HRA")
        self.assertTrue(by_code["il"].portal_name.startswith("Illinois ABE"))
        self.assertEqual(by_code["md"].portal_name, "Maryland myMDTHINK")

        parent = PersonFact(
            person_id="p1",
            age=31,
            is_primary_applicant=True,
            monthly_wages_cents=310_000,  # Crosses 130% FPL for 2-person SNAP ($2,215/mo), stays below 85% SMI for CCDF!
            monthly_unearned_income_cents=0,
            base_period_q1_wages_cents=600_000,
            base_period_q2_wages_cents=620_000,
            base_period_q3_wages_cents=650_000,
            base_period_q4_wages_cents=680_000,
        )
        toddler = PersonFact(
            person_id="c1",
            age=3,
            parent_ids=["p1"],
            months_in_home=12,
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
        )
        case = self._base_case(
            "pa",
            certification_start_date=date(2026, 9, 1),
            months_into_certification=3,
            prior_certified_monthly_gross_cents=180_000,
            vehicles=[VehicleAsset(vehicle_id="v1", fair_market_value_cents=1_200_000, amount_owed_cents=400_000)],
            financial_accounts=[FinancialAccountAsset(account_id="a1", account_type="checking", balance_cents=150_000)],
        )

        # Direct Python Packet & Lifecycle Verification
        for flag_jur in ("pa", "ca", "tx", "nyc", "il", "md"):
            pkt = build_prefilled_portal_packet(self.repo, [parent, toddler], case.model_copy(update={"jurisdiction": flag_jur}))
            self.assertFalse(pkt.auto_submission_supported)
            self.assertEqual(pkt.legal_authorization_disclaimer, LEGAL_BOUNDARY_STAMP)
            self.assertIn("Calculation is not authorization", pkt.legal_authorization_disclaimer)
            self.assertEqual(len(pkt.sections), 6)
            self.assertGreater(len(pkt.verification_manifest), 0)

        lc = evaluate_certification_lifecycle_and_reporting(self.repo, [parent, toddler], case)
        alert_codes = {a.alert_code for a in lc.alerts}
        self.assertIn("SNAP_130_FPL_SIMPLIFIED_REPORT_TRIGGER", alert_codes)
        snap_alert = next(a for a in lc.alerts if a.alert_code == "SNAP_130_FPL_SIMPLIFIED_REPORT_TRIGGER")
        self.assertEqual(snap_alert.due_date, date(2027, 1, 10))
        ccdf_clock = next(c for c in lc.program_clocks if c.program == "Child Care Assistance (CCDF)")
        self.assertEqual(ccdf_clock.trigger_status, "PROTECTED_NO_MID_PERIOD_REPORT_NEEDED")

        # ESAP 24-month elderly/disabled track with $0 wages
        senior = PersonFact(
            person_id="sr1",
            age=68,
            is_primary_applicant=True,
            is_elderly_or_disabled=True,
            monthly_wages_cents=0,
            monthly_unearned_income_cents=115_000,
        )
        lc_esap = evaluate_certification_lifecycle_and_reporting(self.repo, [senior], self._base_case("pa"))
        self.assertTrue(lc_esap.snap_is_esap_24_month)
        snap_esap_clk = next(c for c in lc_esap.program_clocks if c.program == "SNAP")
        self.assertEqual(snap_esap_clk.certification_period_months, 24)
        self.assertIsNone(snap_esap_clk.interim_report_month)

        # Arkansas 2-month postpartum transition warning at month 1
        ar_pp_mom = PersonFact(
            person_id="ar_m",
            age=26,
            is_primary_applicant=True,
            months_postpartum=1,
            was_enrolled_in_medicaid_during_pregnancy=True,
            monthly_wages_cents=280_000,
            monthly_unearned_income_cents=0,
        )
        lc_ar = evaluate_certification_lifecycle_and_reporting(self.repo, [ar_pp_mom], self._base_case("ar"))
        self.assertIn("MEDICAID_POSTPARTUM_PROTECTION_EXPIRING_SEP_TRANSITION", {a.alert_code for a in lc_ar.alerts})

        # FastAPI REST & JSON-RPC 2.0 MCP Tool Verification
        svc = PolicyService(self.repo)
        app, mcp = create_app_and_mcp(lambda: svc)
        client = TestClient(app)

        r_portals = client.get("/api/v1/intake/portals")
        self.assertEqual(r_portals.status_code, 200)
        self.assertEqual(len(r_portals.json()), 61)

        req_json = {
            "members": [parent.model_dump(mode="json"), toddler.model_dump(mode="json")],
            "case": case.model_dump(mode="json"),
        }
        r_pkt = client.post("/api/v1/intake/portal-packet", json=req_json)
        self.assertEqual(r_pkt.status_code, 200)
        self.assertFalse(r_pkt.json()["auto_submission_supported"])
        self.assertIn("Calculation is not authorization", r_pkt.json()["legal_authorization_disclaimer"])

        r_lc = client.post("/api/v1/lifecycle/change-reporting", json=req_json)
        self.assertEqual(r_lc.status_code, 200)
        self.assertEqual(r_lc.json()["alerts"][0]["due_date"], "2027-01-10")

        _ = mcp
        _, jrpc_mcp = create_app_and_mcp(lambda: svc)
        self.assertEqual(mcp_server_version(jrpc_mcp), "5.1.0")
        mcp_pkt = call_mcp_tool(jrpc_mcp, "export_prefilled_portal_packet", {"payload": req_json})
        self.assertFalse(mcp_pkt.structured["auto_submission_supported"])
        mcp_lc = call_mcp_tool(
            jrpc_mcp, "evaluate_lifecycle_and_change_reporting", {"payload": req_json}
        )
        self.assertEqual(mcp_lc.structured["alerts"][0]["due_date"], "2027-01-10")


if __name__ == "__main__":
    unittest.main()
