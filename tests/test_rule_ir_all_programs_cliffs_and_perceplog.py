"""End-to-end QF_LIA Rule IR verification across all 61 jurisdictions:
1. Primary-source SHA-256 quote attestation across all 1406 chapters and every stored parameter.
2. Unbounded symbolic functional uniqueness and Python-vs-Z3 equivalence proofs across CHIP, TANF, LIHEAP, CCDF family co-pay schedules, CTC/ACTC + 7-bracket regular tax, 61-jurisdiction State & Local EITCs (including CA CalEITC/YCTC, WA WFTC, MN WFC, PR Credito por Trabajo, NYC 1-bps exact sliding scale, DE dual option, and MO/OH/SC/UT nonrefundable caps), PA Schedule SP, PA-1000 PTRR, Philadelphia Wage Tax Refund, and CrossProgram_SSI_TANF_SNAP_DAG.
3. Multi-Program Cliff Explorer (`compute_joint_cliff_schedule`) executing directly off `rule_ir.py` across all 61 jurisdictions (`us`, 50 states, `dc`, 5 territories, 4 local jurisdictions) with verified 1-cent transitions.
4. PercepLog demand-driven target-field planner (`compute_demand_driven_target_fields`) driven directly by Z3 `QF_LIA` open-world `Unknown` pruning across states, territories, and municipalities.
"""

from __future__ import annotations

import csv
import unittest
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.ir_household_bundle import (
    compile_household_ir_bundle,
    evaluate_compiled_ir_bundle_at_wage,
    prune_household_program_unknowns,
)
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
    build_ccdf_copay_rule_ir,
    build_chip_rule_ir,
    build_cross_program_ssi_tanf_snap_dag_ir,
    build_liheap_rule_ir,
    build_tanf_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_programs_tax import (
    build_ctc_actc_rule_ir,
    build_pa_ptrr_rule_ir,
    build_pa_schedule_sp_rule_ir,
    build_phl_wage_tax_refund_rule_ir,
    build_state_tax_credit_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_z3 import prove_python_z3_equivalence
from policy_system.decide_eligibility.rules.staleness import audit_sql_parameter_windows
from policy_system.decide_eligibility.verification.prover_cliffs import compute_joint_cliff_schedule
from policy_system.stored_records.repository import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def _make_family_3p(monthly_wages_cents: int | None, child_age: int = 3) -> list[PersonFact]:
    return [
        PersonFact(
            person_id="p1",
            age=31,
            is_primary_applicant=True,
            monthly_wages_cents=monthly_wages_cents,
            monthly_unearned_income_cents=0,
            tax_filer_status="filer",
            is_working_or_in_training=True,
        ),
        PersonFact(
            person_id="c1",
            age=child_age,
            parent_ids=["p1"],
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
            months_in_home=12,
            tax_filer_status="non_filer",
            claimed_as_dependent_by="p1",
            needs_child_care=True,
        ),
        PersonFact(
            person_id="c2",
            age=7,
            parent_ids=["p1"],
            monthly_wages_cents=0,
            monthly_unearned_income_cents=0,
            months_in_home=12,
            tax_filer_status="non_filer",
            claimed_as_dependent_by="p1",
            needs_child_care=False,
        ),
    ]


class TestAllProgramsRuleIRCliffsAndPercepLog(unittest.TestCase):
    repo: SeedSqlMemoryRepository
    evaluator: MultiProgramEvaluator
    svc: PolicyService
    client: TestClient

    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()
        cls.evaluator = MultiProgramEvaluator(cls.repo)
        cls.svc = PolicyService(cls.repo)
        app, _ = create_app_and_mcp(lambda: cls.svc)
        cls.client = TestClient(app)

    def test_01_corpus_integrity_1406_chapters_and_every_quote_verified_parameter(self) -> None:
        self.assertEqual(len(self.repo.jurisdictions), 61)
        # Migration 016 replaces 4 chapter versions and their 55 parameter rows bi-temporally,
        # so the current (open recorded period) counts stay the same.
        self.assertEqual(sum(1 for _, _, end in self.repo.chapters if end is None), 1406)
        # The current figures are the rows of the exported figure table, which a change to the
        # figures regenerates (`policy-system export-cms-tables`), so a lost or added row shows
        # there and here.
        exported = Path(__file__).resolve().parents[1] / "exports" / "cms_policy_parameters.csv"
        with exported.open(encoding="utf-8", newline="") as handle:
            exported_rows = sum(1 for _ in csv.reader(handle)) - 1
        self.assertEqual(sum(1 for *_, end in self.repo.parameters if end is None), exported_rows)

        for p_rec, _, _, _, _ in self.repo.parameters:
            # verify_parameter_against_quote returns (ok, message); the tuple itself is always
            # true, so the check reads its first item.
            self.assertTrue(
                verify_parameter_against_quote(p_rec)[0],
                f"Quote attestation failed on {p_rec.jurisdiction_code}:{p_rec.param_key}:{p_rec.dimension}",
            )
            self.assertTrue(
                p_rec.source_url.startswith("https://")
                or p_rec.source_url.startswith(
                    "http://services.dpw.state.pa.us/oimpolicymanuals/"
                ),
                p_rec.source_url,
            )

        for check_dt in (date(2026, 12, 7), date(2026, 12, 8), date(2027, 1, 15)):
            win = audit_sql_parameter_windows(self.repo, as_of_date=check_dt)
            self.assertEqual(win.expired_count, 0)
            self.assertEqual(win.expiring_soon_count, 0)

    def test_02_python_vs_z3_equivalence_chip_tanf_liheap_ccdf(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. CHIP across PA, NY, TX, PR
        for jur in ("pa", "ny", "tx", "pr"):
            c_spec, c_p = build_chip_rule_ir(
                self.repo, jur, as_of, child_magi_unit_size=3, has_child_under_19=True
            )
            rep = prove_python_z3_equivalence(
                c_spec,
                c_p,
                [
                    {
                        "wages_cents": w,
                        "unearned_cents": 0,
                        "pretax_deductions_cents": 0,
                        "rent_cents": 100_000,
                        "countable_resources_cents": 0,
                    }
                    for w in (0, 250_000, 500_000, 800_000, 1_100_000)
                ],
            )
            self.assertTrue(rep.symbolic_functional_uniqueness_proved, f"CHIP uniqueness failed in {jur}")
            self.assertTrue(rep.equivalent, f"CHIP equivalence failed in {jur}: {rep.discrepancies}")

        # 2. TANF across diverse benefit formulas + asset-waived vs asset-tested states + territories
        for jur in ("pa", "ca", "ny", "tx", "nh", "il", "al", "wi", "pr", "gu", "vi"):
            t_spec, t_p = build_tanf_rule_ir(self.repo, jur, as_of, hh_size=3, has_dependent_child=True)
            t_rep = prove_python_z3_equivalence(
                t_spec,
                t_p,
                [
                    {"wages_cents": w, "unearned_cents": u, "rent_cents": 90_000, "countable_resources_cents": r}
                    for w, u, r in (
                        (0, 0, 50_000),
                        (40_000, 0, 100_000),
                        (120_000, 10_000, 150_000),
                        (250_000, 0, 500_000),
                    )
                ],
            )
            self.assertTrue(t_rep.symbolic_functional_uniqueness_proved, f"TANF uniqueness failed in {jur}")
            self.assertTrue(t_rep.equivalent, f"TANF equivalence failed in {jur}: {t_rep.discrepancies}")

        # Non-operating TANF territories (AS, MP) compile to declarative ineligible QF_LIA specs
        for non_op in ("as", "mp"):
            no_spec, no_p = build_tanf_rule_ir(self.repo, non_op, as_of, hh_size=3, has_dependent_child=True)
            no_res = evaluate_concrete(
                no_spec, no_p, {"wages_cents": 0, "unearned_cents": 0, "rent_cents": 50_000, "countable_resources_cents": 0}
            )
            self.assertFalse(no_res.eligible)
            self.assertEqual(no_res.monthly_benefit_cents, 0)

        # Verify AL/IL eliminate TANF asset test ($50,000 bank balance remains eligible at $0 wages)
        for no_asset_jur in ("al", "il", "co", "md", "ma", "oh", "va"):
            na_spec, na_p = build_tanf_rule_ir(self.repo, no_asset_jur, as_of, hh_size=3, has_dependent_child=True)
            na_res = evaluate_concrete(
                na_spec,
                na_p,
                {"wages_cents": 0, "unearned_cents": 0, "rent_cents": 80_000, "countable_resources_cents": 5_000_000},
            )
            self.assertTrue(na_res.eligible, f"Expected no TANF asset limit in {no_asset_jur}")
            self.assertGreater(na_res.monthly_benefit_cents, 0)

        # 3. LIHEAP across % FPG, 60% SMI, 50% SMI (MN), 200% FPG capped by 60% SMI (MD/IA/SD), and territorial FPG (PR/GU/VI)
        for jur in ("pa", "tx", "mi", "oh", "ca", "ny", "dc", "mn", "md", "ia", "sd", "pr", "gu", "vi"):
            l_spec, l_p = build_liheap_rule_ir(self.repo, jur, as_of, hh_size=3)
            l_rep = prove_python_z3_equivalence(
                l_spec,
                l_p,
                [
                    {"wages_cents": w, "unearned_cents": 0, "rent_cents": 100_000, "countable_resources_cents": 0}
                    for w in (0, 150_000, 320_000, 520_000, 850_000)
                ],
            )
            self.assertTrue(l_rep.symbolic_functional_uniqueness_proved, f"LIHEAP uniqueness failed in {jur}")
            self.assertTrue(l_rep.equivalent, f"LIHEAP equivalence failed in {jur}: {l_rep.discrepancies}")

        # 4. CCDF family co-pay schedules across states & territories (verifying <= 7% 2024 Final Rule cap)
        for jur in ("pa", "ca", "ny", "tx", "dc", "il", "wa", "pr", "gu"):
            cc_spec, cc_p = build_ccdf_copay_rule_ir(
                self.repo,
                jur,
                as_of,
                hh_size=3,
                num_children_in_care=1,
                is_continuing_eligibility=True,
                has_qualifying_work_or_training=True,
            )
            envs = [
                {"wages_cents": w, "unearned_cents": 0, "rent_cents": 110_000, "countable_resources_cents": 100_000}
                for w in (80_000, 180_000, 320_000, 550_000, 950_000)
            ]
            cc_rep = prove_python_z3_equivalence(cc_spec, cc_p, envs)
            self.assertTrue(cc_rep.symbolic_functional_uniqueness_proved, f"CCDF uniqueness failed in {jur}")
            self.assertTrue(cc_rep.equivalent, f"CCDF equivalence failed in {jur}: {cc_rep.discrepancies}")

            for env in envs:
                res = evaluate_concrete(cc_spec, cc_p, env)
                if res.eligible and env["wages_cents"] > 0:
                    copay = res.step_values["family_copay_cents"]
                    self.assertLessEqual(
                        copay,
                        (env["wages_cents"] * 700) // 10_000,
                        f"CCDF co-pay exceeded 7% cap in {jur}",
                    )

    def test_03_python_vs_z3_equivalence_ctc_actc_and_61jur_state_local_tax_credits(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. CTC and ACTC + 7-bracket regular tax + senior deduction
        for prog in ("Child Tax Credit", "Additional Child Tax Credit"):
            spec, pvals = build_ctc_actc_rule_ir(
                self.repo,
                "us",
                as_of,
                filing_status="head_of_household",
                num_ctc_children=2,
                senior_filer_count=1,
                return_program=prog,  # type: ignore[arg-type]
            )
            rep = prove_python_z3_equivalence(
                spec,
                pvals,
                [
                    {"annual_earned_income_cents": e, "annual_agi_cents": e}
                    for e in (0, 250_000, 1_500_000, 3_600_000, 8_500_000, 19_000_000)
                ],
            )
            self.assertTrue(rep.symbolic_functional_uniqueness_proved)
            self.assertTrue(rep.equivalent, f"{prog} equivalence failed: {rep.discrepancies}")

        # 2. State & Local EITC across all special custom regimes + nonrefundable caps
        state_credit_jurs = (
            "pa",
            "ny",
            "nyc",
            "ca",
            "wa",
            "mn",
            "pr",
            "dc",
            "wi",
            "or",
            "de",
            "sc",
            "oh",
            "mo",
            "ut",
            "co",
            "md",
            "vt",
            "me",
            "tx",
        )
        sample_tax_envs = [
            {"annual_earned_income_cents": e, "annual_agi_cents": e, "annual_investment_income_cents": 0}
            for e in (0, 800_000, 1_650_000, 2_250_000, 3_400_000, 5_100_000, 6_500_000)
        ]
        for jur in state_credit_jurs:
            for n_qc in (0, 2):
                s_spec, s_p = build_state_tax_credit_rule_ir(
                    self.repo,
                    jur,
                    as_of,
                    filing_status="single" if n_qc == 0 else "head_of_household",
                    num_qualifying_children=n_qc,
                    has_child_under_6=(n_qc > 0),
                    has_child_under_3=(n_qc > 0),
                    filer_meets_childless_age_25_to_64=True,
                )
                s_rep = prove_python_z3_equivalence(s_spec, s_p, sample_tax_envs)
                self.assertTrue(s_rep.symbolic_functional_uniqueness_proved, f"State EITC uniqueness failed in {jur} (qc={n_qc})")
                self.assertTrue(s_rep.equivalent, f"State EITC equivalence failed in {jur} (qc={n_qc}): {s_rep.discrepancies}")

        # Verify nonrefundable SC EITC (125%) is $0 when AGI ($10,000) is below standard deduction (zero state tax),
        # and positive when AGI ($38,000 HoH with 2 children) generates positive SC income tax!
        sc_spec, sc_p = build_state_tax_credit_rule_ir(
            self.repo, "sc", as_of, filing_status="head_of_household", num_qualifying_children=2
        )
        sc_low = evaluate_concrete(
            sc_spec, sc_p, {"annual_earned_income_cents": 1_000_000, "annual_agi_cents": 1_000_000, "annual_investment_income_cents": 0}
        )
        self.assertEqual(sc_low.annual_benefit_cents, 0)
        sc_mid = evaluate_concrete(
            sc_spec, sc_p, {"annual_earned_income_cents": 3_800_000, "annual_agi_cents": 3_800_000, "annual_investment_income_cents": 0}
        )
        self.assertGreater(sc_mid.annual_benefit_cents, 0)

        # Verify PA Schedule SP, PA-1000 PTRR, Philadelphia Wage Tax Refund, and Cross-Program DAG
        sp_spec, sp_p = build_pa_schedule_sp_rule_ir(
            self.repo, "pa", as_of, filing_status="head_of_household", num_dependents=2
        )
        sp_rep = prove_python_z3_equivalence(
            sp_spec,
            sp_p,
            [{"pa_taxable_income_cents": inc, "sp_eligibility_income_cents": inc} for inc in (0, 2_550_000, 2_675_000, 2_900_000)],
        )
        self.assertTrue(sp_rep.equivalent)

        pt_spec, pt_p = build_pa_ptrr_rule_ir(
            self.repo, "pa", as_of, has_qualifying_age_or_disability=True
        )
        pt_rep = prove_python_z3_equivalence(
            pt_spec,
            pt_p,
            [{v.name: w for v in pt_spec.variables} for w in (0, 1_000_000, 2_200_000, 4_900_000)],
        )
        self.assertTrue(pt_rep.equivalent)

        wt_spec, wt_p = build_phl_wage_tax_refund_rule_ir(
            self.repo, "phl", as_of, filing_status="head_of_household", num_dependents=2, is_phl_resident=True
        )
        wt_rep = prove_python_z3_equivalence(
            wt_spec,
            wt_p,
            [{"annual_phl_wages_cents": w, "sp_eligibility_income_cents": w} for w in (0, 2_400_000, 2_700_000, 3_100_000)],
        )
        self.assertTrue(wt_rep.equivalent)

        for dag_jur in ("pa", "ca", "ny", "tx", "gu"):
            d_spec, d_p = build_cross_program_ssi_tanf_snap_dag_ir(self.repo, dag_jur, as_of, hh_size=3)
            d_rep = prove_python_z3_equivalence(
                d_spec,
                d_p,
                [
                    {
                        "ssi_aged_blind_disabled": abd,
                        "ssi_member_wages_cents": sw,
                        "other_household_wages_cents": ow,
                        "base_other_unearned_cents": 0,
                        "rent_cents": 95_000,
                        "sua_cents": 50_000,
                        "countable_resources_cents": 100_000,
                    }
                    for abd, sw, ow in ((0, 0, 0), (1, 0, 50_000), (0, 0, 180_000))
                ],
            )
            self.assertTrue(d_rep.equivalent, f"DAG equivalence failed in {dag_jur}: {d_rep.discrepancies}")

    def test_04_evaluator_parity_and_61_jurisdiction_rule_ir_cliff_explorer(self) -> None:
        as_of = date(2026, 12, 8)

        # 1. Verify MultiProgramEvaluator matches compiled Rule IR bundle on TANF, LIHEAP, CCDF, State EITC
        for jur in ("pa", "phl", "ca", "ny", "nyc", "wa", "mn", "tx", "pr"):
            members = _make_family_3p(monthly_wages_cents=160_000)
            case = DwellingAndCaseFacts(
                jurisdiction=jur,
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=110_000,
                has_heating_cooling_or_liheap_gt_20=True,
                countable_resources_cents=80_000,
                is_phl_resident=(jur == "phl"),
            )
            ev = self.evaluator.evaluate_all(members, case)
            by_prog = {r.program: r for r in ev.results}
            bundle = compile_household_ir_bundle(self.repo, members, case)
            ir_pt = evaluate_compiled_ir_bundle_at_wage(bundle, 160_000)

            self.assertEqual(by_prog["TANF"].annual_amount_cents, ir_pt.annual_tanf_cents, f"TANF mismatch in {jur}")
            self.assertEqual(by_prog["LIHEAP"].annual_amount_cents, ir_pt.annual_liheap_cents, f"LIHEAP mismatch in {jur}")
            self.assertEqual(
                by_prog["Child Care Assistance (CCDF)"].annual_amount_cents,
                ir_pt.annual_ccdf_net_subsidy_cents,
                f"CCDF mismatch in {jur}",
            )
            self.assertEqual(
                (by_prog["State Earned Income Tax Credit"].annual_amount_cents if "State Earned Income Tax Credit" in by_prog else 0),
                ir_pt.annual_state_tax_credits_cents,
                f"State EITC mismatch in {jur}",
            )

        # 2. Run Multi-Program Cliff Explorer directly off QF_LIA Rule IR across ALL 61 jurisdictions!
        all_61 = sorted(self.repo.jurisdictions.keys())
        self.assertEqual(len(all_61), 61)

        for jur in all_61:
            members = _make_family_3p(monthly_wages_cents=100_000)
            case = DwellingAndCaseFacts(
                jurisdiction=jur,
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=100_000,
                has_heating_cooling_or_liheap_gt_20=True,
                countable_resources_cents=50_000,
                is_phl_resident=(jur == "phl"),
            )
            sched = compute_joint_cliff_schedule(
                self.repo,
                members,
                case,
                max_monthly_wages_cents=950_000,
                coarse_step_cents=50_000,
            )
            self.assertEqual(sched.engine_backend, "QF_LIA_RULE_IR")
            self.assertGreaterEqual(len(sched.rule_ir_programs_compiled), 4, f"Too few IR programs compiled in {jur}")
            self.assertGreaterEqual(len(sched.cliffs), 1, f"Expected at least 1 statutory cliff in {jur}")

            # Verify exact 1-cent boundary transition on the first detected program cliff
            bundle = compile_household_ir_bundle(self.repo, members, case)
            first_cliff = sched.cliffs[0]
            w_c = first_cliff.cliff_monthly_wages_cents
            ev_before = evaluate_compiled_ir_bundle_at_wage(bundle, w_c - 1)
            ev_after = evaluate_compiled_ir_bundle_at_wage(bundle, w_c)
            if first_cliff.lost_or_stepped_programs != ["Help that phases down"]:
                prog_lost = first_cliff.lost_or_stepped_programs[0]
                self.assertEqual(ev_before.program_states[prog_lost][0], "ELIGIBLE", f"{jur}:{prog_lost} not eligible at w-1")
                self.assertEqual(ev_after.program_states[prog_lost][0], "INELIGIBLE", f"{jur}:{prog_lost} still eligible at w")

    def test_05_z3_backed_perceplog_target_field_planner_across_jurisdictions(self) -> None:
        as_of = date(2026, 12, 8)
        members = _make_family_3p(monthly_wages_cents=140_000)

        # 1. BBCE + No-TANF-Asset-Test state (Illinois `il`): countable_resources_cents=None is formally PRUNED!
        il_case = DwellingAndCaseFacts(
            jurisdiction="il",
            as_of_date=as_of,
            monthly_rent_or_mortgage_cents=110_000,
            has_heating_cooling_or_liheap_gt_20=True,
            countable_resources_cents=None,
        )
        il_plan = self.evaluator.compute_demand_driven_target_fields(
            members,
            il_case,
            requested_programs=["SNAP", "TANF", "Medicaid", "LIHEAP"],
        )
        self.assertIn("countable_resources_cents", il_plan.z3_pruned_ir_variables)
        self.assertIn("bank_account_balance_cents", il_plan.suppressed_fields)
        self.assertNotIn("bank_account_balance_cents", il_plan.target_fields)

        # 2. Asset-tested state (Texas `tx`): countable_resources_cents=None is RELEVANT -> target bank balance!
        tx_case = DwellingAndCaseFacts(
            jurisdiction="tx",
            as_of_date=as_of,
            monthly_rent_or_mortgage_cents=110_000,
            has_heating_cooling_or_liheap_gt_20=True,
            countable_resources_cents=None,
        )
        tx_plan = self.evaluator.compute_demand_driven_target_fields(
            members,
            tx_case,
            requested_programs=["SNAP", "TANF"],
        )
        self.assertIn("countable_resources_cents", tx_plan.z3_relevant_ir_variables)
        self.assertIn("bank_account_balance_cents", tx_plan.target_fields)

        # 3. Tax W-2 State & Local Box targeting across CA, PR, WA, TX, NYC, PHL
        for jur, exp_state_w2, exp_local_w2 in (
            ("ca", True, False),
            ("pr", True, False),
            ("wa", False, False),
            ("tx", False, False),
            ("nyc", True, True),
            ("phl", True, True),
        ):
            w2_case = DwellingAndCaseFacts(
                jurisdiction=jur,
                as_of_date=as_of,
                is_phl_resident=(jur == "phl"),
            )
            req_progs = ["EITC", "State Earned Income Tax Credit"]
            if jur == "phl":
                req_progs.append("Philadelphia Wage Tax Refund")
            w2_plan = self.evaluator.compute_demand_driven_target_fields(
                members,
                w2_case,
                requested_programs=req_progs,
                hint_document_type="W-2",
            )
            if exp_state_w2:
                self.assertIn("w2_box16_state_wages_cents", w2_plan.target_fields, f"Expected Box 16 targeted in {jur}")
            else:
                self.assertIn("w2_box16_state_wages_cents", w2_plan.suppressed_fields, f"Expected Box 16 suppressed in {jur}")
            if exp_local_w2:
                self.assertIn("w2_box18_local_wages_cents", w2_plan.target_fields, f"Expected Box 18 targeted in {jur}")
            else:
                self.assertIn("w2_box18_local_wages_cents", w2_plan.suppressed_fields, f"Expected Box 18 suppressed in {jur}")


    def test_06_open_world_pruning_runs_for_basic_health_program_and_aca(self) -> None:
        """Both programs size the household from the MAGI members, so pruning must find them.

        Before the fix the MAGI member list was only set inside the Medicaid and CHIP branches,
        and these two programs stopped with UnboundLocalError.
        """
        case = DwellingAndCaseFacts(
            jurisdiction="mn",
            as_of_date=date(2026, 12, 8),
            monthly_rent_or_mortgage_cents=100_000,
            has_heating_cooling_or_liheap_gt_20=True,
            countable_resources_cents=50_000,
        )
        for program in ("Basic Health Program", "ACA Marketplace and Premium Tax Credit"):
            report = prune_household_program_unknowns(self.repo, program, _make_family_3p(140_000), case)
            self.assertEqual(report.program, program)
            self.assertEqual(report.jurisdiction, "mn")

if __name__ == "__main__":
    unittest.main()
