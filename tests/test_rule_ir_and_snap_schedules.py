"""
End-to-end verification of QF_LIA Rule IR Core and 53-Jurisdiction SNAP Schedules:
  1. Two-file SQL baseline (`001_schema.sql` + `002_seed_programs.sql`) followed by numbered migrations
  2. Full 53-jurisdiction primary-source SNAP SUA & BBCE tables + Alaska (Urban, Rural 1, Rural 2 + 6 SUA regions), Hawaii, Guam, USVI, NJ $95 minimum supplement, NC exact cents, and Section 3(u)(2) 18+ caps
  3. Declarative QF_LIA Rule IR compiler (`rule_ir.py`) with unbounded symbolic functional uniqueness + 150+ randomized/boundary Python-vs-Z3 bisimulation proofs
  4. Three-valued Open-World (`Unknown` free-variable) Z3 symbolic pruning across real human-services workflows
  5. Cross-Program `SSI -> TANF -> SNAP` statutory dependency DAG + FastAPI & MCP endpoints
"""

from __future__ import annotations

import random
import re
import unittest
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    compute_irs_eic_table_credit_cents,
    resolve_snap_utility_allowance,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.ir_household_bundle import (
    prune_household_program_unknowns,
)
from policy_system.decide_eligibility.rules.ir_programs_cash_and_care import (
    build_cross_program_ssi_tanf_snap_dag_ir,
)
from policy_system.decide_eligibility.rules.ir_programs_core_benefits import (
    build_medicaid_magi_rule_ir,
    build_snap_rule_ir,
    build_ssi_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_programs_tax import build_federal_eitc_rule_ir
from policy_system.decide_eligibility.rules.ir_z3 import (
    prove_python_z3_equivalence,
    prune_open_world_unknowns,
    solve_ir_unsat_core_and_recourse,
)
from policy_system.decide_eligibility.rules.staleness import audit_sql_parameter_windows
from policy_system.stored_records.repository import verify_parameter_against_quote
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO_ROOT = Path(__file__).resolve().parents[1]

ALL_53_SNAP_JURISDICTIONS: tuple[str, ...] = (
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "dc", "fl",
    "ga", "gu", "hi", "id", "il", "in", "ia", "ks", "ky", "la",
    "me", "md", "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv",
    "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok", "or", "pa",
    "ri", "sc", "sd", "tn", "tx", "ut", "vt", "vi", "va", "wa",
    "wv", "wi", "wy",
)


class RuleIRAnd53JurisdictionSnapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()
        cls.ev = MultiProgramEvaluator(cls.repo)
        cls.svc = PolicyService(cls.repo)
        cls.app, cls.mcp = create_app_and_mcp(lambda: cls.svc)
        cls.client = TestClient(cls.app)

    def test_01_greenfield_two_file_sql_baseline_and_1473_quote_attestations(self) -> None:
        mig_files = sorted(p.name for p in (REPO_ROOT / "migrations").glob("*.sql"))
        self.assertEqual(mig_files[:2], ["001_schema.sql", "002_seed_programs.sql"])
        # Later files are numbered migrations applied in order after the two-file baseline.
        self.assertTrue(all(re.fullmatch(r"\d{3}_[a-z0-9_]+\.sql", name) for name in mig_files))
        self.assertEqual(len({name[:3] for name in mig_files}), len(mig_files))
        self.assertGreaterEqual(len(self.repo.parameters), 1473)

        for p_rec, _es, _ee, _rs, _re in self.repo.parameters:
            ok, msg = verify_parameter_against_quote(p_rec)
            self.assertTrue(ok, f"{p_rec.jurisdiction_code}:{p_rec.param_key}:{p_rec.dimension}: {msg}")

        for check_dt in (date(2026, 12, 8), date(2027, 1, 15)):
            rep = audit_sql_parameter_windows(self.repo, as_of_date=check_dt, warn_within_days=60)
            self.assertEqual(rep.expired_count, 0)
            self.assertEqual(rep.expiring_soon_count, 0)

    def test_02_all_53_snap_jurisdictions_plus_municipal_evaluate_cleanly(self) -> None:
        self.assertEqual(len(ALL_53_SNAP_JURISDICTIONS), 53)
        as_of = date(2026, 12, 8)
        roster_3p = [
            PersonFact(person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=120_000, monthly_unearned_income_cents=0),
            PersonFact(person_id="c1", age=8, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0),
            PersonFact(person_id="c2", age=5, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0),
        ]
        for jcode in (*ALL_53_SNAP_JURISDICTIONS, "phl", "nyc", "chi", "cook"):
            res = self.ev.evaluate_all(
                roster_3p,
                DwellingAndCaseFacts(
                    jurisdiction=jcode,
                    as_of_date=as_of,
                    monthly_rent_or_mortgage_cents=95_000,
                    has_heating_cooling_or_liheap_gt_20=True,
                ),
            )
            snap = next(r for r in res.results if r.program == "SNAP")
            self.assertEqual(snap.status, "ELIGIBLE", f"Expected ELIGIBLE in {jcode}, got {snap.status}: {snap.reason}")
            self.assertGreater(snap.monthly_amount_cents, 0, f"Zero allotment in {jcode}")

    def test_03_alaska_hawaii_guam_usvi_nj_nc_and_section_3u2_caps(self) -> None:
        as_of = date(2026, 12, 8)
        zero_inc_4p = [
            PersonFact(person_id=f"m{i}", age=(35 if i == 1 else 6 + i), is_primary_applicant=(i == 1), monthly_wages_cents=0, monthly_unearned_income_cents=0)
            for i in range(1, 5)
        ]

        # Alaska Urban ($1,306), Rural 1 ($1,666), Rural 2 ($2,027) 4-person max allotments
        for region, expected_4p in [("urban", 130_600), ("rural_1", 166_600), ("rural_2", 202_700)]:
            ak_res = self.ev.evaluate_all(
                zero_inc_4p,
                DwellingAndCaseFacts(
                    jurisdiction="ak",
                    as_of_date=as_of,
                    monthly_rent_or_mortgage_cents=100_000,
                    has_heating_cooling_or_liheap_gt_20=True,
                    snap_allotment_region=region,  # type: ignore[arg-type]
                ),
            )
            ak_snap = next(r for r in ak_res.results if r.program == "SNAP")
            self.assertEqual(ak_snap.monthly_amount_cents, expected_4p)

        # All 6 Alaska regional HCSUAs for FY2027 (Alaska SNAP Manual Addendum 4, effective
        # October 1, 2026). The test used the FY2026 amounts on a December 2026 date.
        ak_expected_suas = {
            "central": 64_700,
            "northern": 85_400,
            "northwest": 114_600,
            "southcentral": 61_200,
            "southeast": 53_500,
            "southwest": 110_100,
        }
        for reg_slug, exp_sua in ak_expected_suas.items():
            sua_c, _, err = resolve_snap_utility_allowance(
                self.repo,
                "ak",
                as_of,
                3,
                DwellingAndCaseFacts(
                    jurisdiction="ak",
                    as_of_date=as_of,
                    has_heating_cooling_or_liheap_gt_20=True,
                    snap_sua_region=reg_slug,
                ),
            )
            self.assertIsNone(err)
            self.assertEqual(sua_c, exp_sua)

        # Hawaii ($1,655 4p max, $1,036 shelter cap, $469 4p electric/gas standard), Guam ($1,507), USVI ($1,315)
        for jcode, exp_max in [("hi", 165_500), ("gu", 150_700), ("vi", 131_500)]:
            j_res = self.ev.evaluate_all(
                zero_inc_4p,
                DwellingAndCaseFacts(
                    jurisdiction=jcode,
                    as_of_date=as_of,
                    monthly_rent_or_mortgage_cents=80_000,
                    has_heating_cooling_or_liheap_gt_20=True,
                ),
            )
            j_snap = next(r for r in j_res.results if r.program == "SNAP")
            self.assertEqual(j_snap.monthly_amount_cents, exp_max)

        hi_sua_4p, _, _ = resolve_snap_utility_allowance(
            self.repo,
            "hi",
            as_of,
            4,
            DwellingAndCaseFacts(jurisdiction="hi", as_of_date=as_of, has_heating_cooling_or_liheap_gt_20=True),
        )
        self.assertEqual(hi_sua_4p, 46_900)

        # North Carolina FY2027 (NC DHHS FNS 360, September 30, 2026): $659 1p HCSUA, $43 TUA. The
        # FY2026 amounts were $636.74 and $42.11 (FNS FY2026 table); the test used them on a
        # December 2026 date.
        nc_hc, _, _ = resolve_snap_utility_allowance(
            self.repo,
            "nc",
            as_of,
            1,
            DwellingAndCaseFacts(jurisdiction="nc", as_of_date=as_of, utility_allowance_tier="hcsua"),
        )
        nc_tua, _, _ = resolve_snap_utility_allowance(
            self.repo,
            "nc",
            as_of,
            1,
            DwellingAndCaseFacts(jurisdiction="nc", as_of_date=as_of, utility_allowance_tier="tua"),
        )
        self.assertEqual(nc_hc, 65_900)
        self.assertEqual(nc_tua, 4_300)

        # New Jersey $95 state minimum supplement: 1p household earning $1,950/mo with $0 rent/utilities
        # Gross limit (185% of $1,330 = $2,460.50) passes; net = $1,950*0.8 - $217 = $1,343 > $1,330 fails;
        # at $1,800/mo wages ($0 rent/utilities): net = $1,440 - $217 = $1,223 <= $1,330; 30% = $367 > $306 max ->
        # federal 1-2p min = $25 -> NJ state supplement (+$70) raises total monthly allotment to $95 ($9,500 cents)!
        nj_1p = [
            PersonFact(person_id="p1", age=40, is_primary_applicant=True, monthly_wages_cents=180_000, monthly_unearned_income_cents=0)
        ]
        nj_res = self.ev.evaluate_all(
            nj_1p,
            DwellingAndCaseFacts(
                jurisdiction="nj",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=0,
                has_heating_cooling_or_liheap_gt_20=False,
            ),
        )
        nj_snap = next(r for r in nj_res.results if r.program == "SNAP")
        self.assertEqual(nj_snap.status, "ELIGIBLE")
        self.assertEqual(nj_snap.monthly_amount_cents, 9_500)
        ws_nj = {w.step: w.amount_cents for w in nj_snap.worksheet}
        self.assertEqual(ws_nj["state_minimum_supplement"], 7_000)

        # Section 3(u)(2) 18+ member maximum allotment caps ($3,887 48-state, $7,705 AK Rural 2, $6,289 HI)
        roster_19p = [
            PersonFact(person_id=f"p{i}", age=(42 if i == 1 else (i % 16) + 1), is_primary_applicant=(i == 1), monthly_wages_cents=0, monthly_unearned_income_cents=0)
            for i in range(1, 20)
        ]
        for jcode, reg, exp_cap in [("pa", None, 388_700), ("ak", "rural_2", 770_500), ("hi", None, 628_900)]:
            cap_res = self.ev.evaluate_all(
                roster_19p,
                DwellingAndCaseFacts(
                    jurisdiction=jcode,
                    as_of_date=as_of,
                    monthly_rent_or_mortgage_cents=0,
                    has_heating_cooling_or_liheap_gt_20=False,
                    snap_allotment_region=reg,  # type: ignore[arg-type]
                ),
            )
            cap_snap = next(r for r in cap_res.results if r.program == "SNAP")
            self.assertEqual(cap_snap.monthly_amount_cents, exp_cap)

        # Non-BBCE asset test in Indiana ($3,000 general / $4,750 elderly-disabled) vs BBCE waiver in PA
        in_worker = [PersonFact(person_id="p1", age=33, is_primary_applicant=True, monthly_wages_cents=90_000, monthly_unearned_income_cents=0)]
        in_over_asset = self.ev.evaluate_all(
            in_worker,
            DwellingAndCaseFacts(
                jurisdiction="in",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=60_000,
                has_heating_cooling_or_liheap_gt_20=True,
                countable_resources_cents=350_000,
            ),
        )
        self.assertEqual(next(r for r in in_over_asset.results if r.program == "SNAP").status, "INELIGIBLE")

        in_senior = [PersonFact(person_id="p1", age=66, is_primary_applicant=True, is_elderly_or_disabled=True, monthly_wages_cents=0, monthly_unearned_income_cents=90_000)]
        in_senior_ok = self.ev.evaluate_all(
            in_senior,
            DwellingAndCaseFacts(
                jurisdiction="in",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=60_000,
                has_heating_cooling_or_liheap_gt_20=True,
                countable_resources_cents=450_000,  # <= $4,750 elderly/disabled limit!
            ),
        )
        self.assertEqual(next(r for r in in_senior_ok.results if r.program == "SNAP").status, "ELIGIBLE")

    def test_04_python_vs_z3_qf_lia_bisimulation_across_programs_and_evaluator(self) -> None:
        rng = random.Random(20261208)
        as_of = date(2026, 12, 8)

        # 1. SNAP bisimulation across PA, AK Rural 2, HI, NJ, IN (non-BBCE), and GU + 1-to-1 check vs MultiProgramEvaluator
        for jcode, reg, has_ed, hh_sz in [
            ("pa", None, False, 3),
            ("ak", "rural_2", False, 4),
            ("hi", None, True, 2),
            ("nj", None, False, 1),
            ("in", None, False, 2),
            ("gu", None, False, 5),
        ]:
            spec, pvals = build_snap_rule_ir(
                self.repo,
                jcode,
                as_of,
                hh_sz,
                has_elderly_or_disabled=has_ed,
                snap_allotment_region=reg,  # type: ignore[arg-type]
            )
            envs: list[dict[str, int]] = []
            for _ in range(25):
                envs.append(
                    {
                        "wages_cents": rng.choice([0, 50_000, 145_037, 231_999, 340_000, 510_000]),
                        "unearned_cents": rng.choice([0, 22_513, 95_000, 180_000]),
                        "rent_cents": rng.choice([0, 45_000, 115_000, 220_000]),
                        "sua_cents": rng.choice([0, 34_800, 59_100, 88_700]),
                        "medical_cents": rng.choice([0, 3_500, 18_450]),
                        "dependent_care_cents": rng.choice([0, 25_000]),
                        "child_support_cents": rng.choice([0, 15_000]),
                        "countable_resources_cents": rng.choice([0, 250_000, 400_000, 900_000]),
                        "internet_fee_stripped_cents": rng.choice([0, 6_500]),
                    }
                )
            rep = prove_python_z3_equivalence(spec, pvals, envs)
            self.assertTrue(rep.symbolic_functional_uniqueness_proved)
            self.assertTrue(rep.equivalent, f"Discrepancy in SNAP {jcode}: {rep.discrepancies}")

            # Verify concrete Rule IR matches MultiProgramEvaluator._eval_snap to the exact cent!
            sua_resolved, _, _ = resolve_snap_utility_allowance(
                self.repo,
                jcode,
                as_of,
                hh_sz,
                DwellingAndCaseFacts(
                    jurisdiction=jcode,
                    as_of_date=as_of,
                    has_heating_cooling_or_liheap_gt_20=True,
                ),
            )
            for sample_w in (0, 145_037, 260_000, 480_000):
                env_chk = {
                    "wages_cents": sample_w,
                    "unearned_cents": 15_000,
                    "rent_cents": 95_000,
                    "sua_cents": sua_resolved,
                    "medical_cents": (14_000 if has_ed else 0),
                    "dependent_care_cents": 0,
                    "child_support_cents": 0,
                    "countable_resources_cents": 150_000,
                    "internet_fee_stripped_cents": 5_000,
                }
                ir_out = evaluate_concrete(spec, pvals, env_chk)
                roster = [
                    PersonFact(
                        person_id="p1",
                        age=(67 if has_ed else 34),
                        is_primary_applicant=True,
                        is_elderly_or_disabled=has_ed,
                        monthly_wages_cents=sample_w,
                        monthly_unearned_income_cents=15_000,
                        monthly_medical_expenses_cents=(14_000 if has_ed else 0),
                    ),
                    *[
                        PersonFact(person_id=f"c{k}", age=5 + k, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0)
                        for k in range(1, hh_sz)
                    ],
                ]
                ev_out = next(
                    r
                    for r in self.ev.evaluate_all(
                        roster,
                        DwellingAndCaseFacts(
                            jurisdiction=jcode,
                            as_of_date=as_of,
                            monthly_rent_or_mortgage_cents=95_000,
                            has_heating_cooling_or_liheap_gt_20=True,
                            countable_resources_cents=150_000,
                            internet_fee_included_in_utility_cents=5_000,
                            snap_allotment_region=reg,  # type: ignore[arg-type]
                        ),
                    ).results
                    if r.program == "SNAP"
                )
                self.assertEqual(ir_out.eligible, ev_out.status == "ELIGIBLE")
                self.assertEqual(ir_out.monthly_benefit_cents, ev_out.monthly_amount_cents)

        # 2. Medicaid MAGI bisimulation (PA expansion, TX TP 08 parent, GA non-expansion)
        for j_med, has_kid in [("pa", False), ("tx", True), ("ga", False)]:
            mspec, mpvals = build_medicaid_magi_rule_ir(self.repo, j_med, as_of, 2, adult_count=1, has_dependent_child=has_kid)
            menvs = [
                {
                    "wages_cents": rng.randint(0, 350_000),
                    "unearned_cents": rng.choice([0, 20_000]),
                    "pretax_deductions_cents": rng.choice([0, 15_000]),
                    "rent_cents": rng.randint(0, 200_000),
                    "countable_resources_cents": rng.randint(0, 900_000),
                }
                for _ in range(20)
            ]
            mrep = prove_python_z3_equivalence(mspec, mpvals, menvs)
            self.assertTrue(mrep.equivalent)

        # 3. SSI bisimulation (CY2026 & CY2027)
        for ssi_dt in (date(2026, 12, 8), date(2027, 1, 15)):
            sspec, spvals = build_ssi_rule_ir(self.repo, "pa", ssi_dt)
            senvs = [
                {
                    "is_aged_blind_or_disabled": rng.choice([0, 1]),
                    "wages_cents": rng.choice([0, 6_500, 8_500, 75_319, 240_000]),
                    "unearned_cents": rng.choice([0, 1_000, 2_000, 45_000, 120_000]),
                    "countable_resources_cents": rng.choice([0, 150_000, 200_000, 250_000]),
                }
                for _ in range(25)
            ]
            srep = prove_python_z3_equivalence(sspec, spvals, senvs)
            self.assertTrue(srep.equivalent)

        # 4. Federal EITC bisimulation + exact 1-to-1 parity with IRS Pub. 596 EIC Table helper
        espec, epvals = build_federal_eitc_rule_ir(
            self.repo, "pa", date(2026, 12, 8), filing_status="head_of_household", num_qualifying_children=2
        )
        eenvs = [
            {
                "annual_earned_income_cents": w,
                "annual_agi_cents": w + extra_agi,
                "annual_investment_income_cents": inv,
            }
            for w in (0, 50, 10_000, 1_450_000, 2_400_000, 3_678_943, 5_950_000)
            for extra_agi in (0, 450_000)
            for inv in (0, 1_195_000, 1_500_000)
        ]
        erep = prove_python_z3_equivalence(espec, epvals, eenvs)
        self.assertTrue(erep.equivalent)
        for sample_earn in (1_450_000, 2_400_000, 3_678_943):
            ir_e = evaluate_concrete(
                espec,
                epvals,
                {
                    "annual_earned_income_cents": sample_earn,
                    "annual_agi_cents": sample_earn,
                    "annual_investment_income_cents": 0,
                },
            )
            direct_e = compute_irs_eic_table_credit_cents(
                sample_earn,
                epvals[("eitc_max_credit_cents", "children:2")],
                epvals[("eitc_phase_in_bps", "children:2")],
                epvals[("eitc_phase_out_bps", "children:2")],
                epvals[("eitc_phase_out_start_cents", "resolved")],
                epvals[("eitc_completed_phaseout_dollars", "resolved")] * 100,
            )
            self.assertEqual(ir_e.annual_benefit_cents, direct_e)

        # 5. Cross-Program SSI -> TANF -> SNAP DAG bisimulation
        dspec, dpvals = build_cross_program_ssi_tanf_snap_dag_ir(self.repo, "pa", date(2027, 1, 15), 3)
        denvs = [
            {
                "ssi_aged_blind_disabled": 1,
                "ssi_member_wages_cents": rng.choice([0, 40_000, 120_000]),
                "other_household_wages_cents": rng.choice([0, 30_000, 90_000]),
                "base_other_unearned_cents": rng.choice([0, 25_000]),
                "rent_cents": rng.choice([0, 85_000, 150_000]),
                "sua_cents": 88_700,
                "countable_resources_cents": rng.choice([50_000, 150_000, 350_000]),
            }
            for _ in range(25)
        ]
        drep = prove_python_z3_equivalence(dspec, dpvals, denvs)
        self.assertTrue(drep.equivalent)

    def test_05_open_world_unknown_variable_pruning_theorems(self) -> None:
        as_of = date(2026, 12, 8)

        # Theorem 1: High-income SNAP applicant ($5,200/mo 1p PA) -> rent, SUA, childcare, and assets are ALL pruned!
        rep_high = prune_household_program_unknowns(
            self.repo,
            "SNAP",
            [PersonFact(person_id="p1", age=32, is_primary_applicant=True, monthly_wages_cents=520_000, monthly_unearned_income_cents=0)],
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=None,
                has_heating_cooling_or_liheap_gt_20=None,
                countable_resources_cents=None,
                dependent_care_unknown=True,
            ),
        )
        self.assertEqual(rep_high.eligibility_modality, "CERTAIN_INELIGIBLE")
        self.assertIn("SNAP_GROSS_INCOME_LIMIT", rep_high.universal_violated_rule_ids)
        self.assertEqual(rep_high.relevant_unknowns, [])
        for pruned_var in ("rent_cents", "sua_cents", "dependent_care_cents", "countable_resources_cents"):
            self.assertIn(pruned_var, rep_high.pruned_irrelevant_unknowns)

        # Theorem 2: BBCE asset waiver (PA) prunes unknown liquid assets, while non-BBCE (IN) flags them relevant
        for jcode, expect_pruned in [("pa", True), ("in", False)]:
            rep_asset = prune_household_program_unknowns(
                self.repo,
                "SNAP",
                [PersonFact(person_id="p1", age=32, is_primary_applicant=True, monthly_wages_cents=110_000, monthly_unearned_income_cents=0)],
                DwellingAndCaseFacts(
                    jurisdiction=jcode,
                    as_of_date=as_of,
                    monthly_rent_or_mortgage_cents=80_000,
                    has_heating_cooling_or_liheap_gt_20=True,
                    countable_resources_cents=None,
                ),
            )
            if expect_pruned:
                self.assertEqual(rep_asset.eligibility_modality, "CERTAIN_ELIGIBLE")
                self.assertTrue(rep_asset.benefit_is_exact)
                self.assertIn("countable_resources_cents", rep_asset.pruned_irrelevant_unknowns)
            else:
                self.assertEqual(rep_asset.eligibility_modality, "CONTINGENT")
                self.assertIn("countable_resources_cents", rep_asset.eligibility_relevant_unknowns)

        # Theorem 3: Non-elderly shelter-cap saturation! At $1,800/mo wages and $2,000/mo verified rent in PA (1p),
        # rent alone ($2,000 - $611.50 = $1,388.50) already saturates the $769 shelter cap -> unknown SUA is PRUNED!
        rep_sat = prune_household_program_unknowns(
            self.repo,
            "SNAP",
            [PersonFact(person_id="p1", age=32, is_primary_applicant=True, monthly_wages_cents=180_000, monthly_unearned_income_cents=0)],
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=200_000,
                has_heating_cooling_or_liheap_gt_20=None,
                countable_resources_cents=None,
            ),
        )
        self.assertEqual(rep_sat.eligibility_modality, "CERTAIN_ELIGIBLE")
        self.assertTrue(rep_sat.benefit_is_exact)
        self.assertEqual(rep_sat.min_possible_monthly_benefit_cents, 16_900)
        self.assertEqual(rep_sat.max_possible_monthly_benefit_cents, 16_900)
        self.assertIn("sua_cents", rep_sat.pruned_irrelevant_unknowns)
        self.assertIn("countable_resources_cents", rep_sat.pruned_irrelevant_unknowns)

        # Theorem 4: Medicaid expansion adult at $1,200/mo electronic wage match -> rent, assets, and pre-tax deductions ALL pruned!
        rep_med = prune_household_program_unknowns(
            self.repo,
            "Medicaid",
            [PersonFact(person_id="p1", age=29, is_primary_applicant=True, monthly_wages_cents=None, monthly_unearned_income_cents=0)],
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=as_of,
                electronic_wage_match_monthly_cents=120_000,
                monthly_rent_or_mortgage_cents=None,
                countable_resources_cents=None,
                pretax_deductions_unknown=True,
            ),
        )
        self.assertEqual(rep_med.eligibility_modality, "CERTAIN_ELIGIBLE")
        self.assertEqual(rep_med.relevant_unknowns, [])
        for pvar in ("pretax_deductions_cents", "rent_cents", "countable_resources_cents"):
            self.assertIn(pvar, rep_med.pruned_irrelevant_unknowns)

        # Theorem 5: a 3p PA SNAP household at $3,300/mo wages with unknown rent ($0 SUA) is under
        # Pennsylvania's 200% broad-based categorical eligibility limit, so no net income or
        # resource limit applies (7 CFR 273.2(j)(2)(iii); PA SNAP Handbook 512.1). It is eligible
        # whatever its rent: $81 with no rent, more as rent raises the shelter deduction.
        rep_cont = prune_household_program_unknowns(
            self.repo,
            "SNAP",
            [
                PersonFact(person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=330_000, monthly_unearned_income_cents=0),
                PersonFact(person_id="c1", age=8, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0),
                PersonFact(person_id="c2", age=5, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0),
            ],
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=None,
                has_heating_cooling_or_liheap_gt_20=False,
                countable_resources_cents=None,
            ),
        )
        self.assertEqual(rep_cont.eligibility_modality, "CERTAIN_ELIGIBLE")
        self.assertEqual(rep_cont.min_possible_monthly_benefit_cents, 8_100)
        self.assertGreater(rep_cont.max_possible_monthly_benefit_cents, 8_100)
        self.assertEqual(rep_cont.relevant_unknowns, ["rent_cents"])
        self.assertIn("countable_resources_cents", rep_cont.pruned_irrelevant_unknowns)

        # Theorem 6: in Kansas, which has no broad-based categorical eligibility, a 3p household
        # at $2,300/mo meets the 130% gross limit but must still pass the net income and
        # resource limits, so it stays CONTINGENT on rent and resources.
        rep_ks = prune_household_program_unknowns(
            self.repo,
            "SNAP",
            [
                PersonFact(person_id="p1", age=34, is_primary_applicant=True, monthly_wages_cents=230_000, monthly_unearned_income_cents=0),
                PersonFact(person_id="c1", age=8, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0),
                PersonFact(person_id="c2", age=5, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0),
            ],
            DwellingAndCaseFacts(
                jurisdiction="ks",
                as_of_date=as_of,
                monthly_rent_or_mortgage_cents=None,
                has_heating_cooling_or_liheap_gt_20=False,
                countable_resources_cents=None,
            ),
        )
        self.assertEqual(rep_ks.eligibility_modality, "CONTINGENT")
        self.assertEqual(rep_ks.min_possible_monthly_benefit_cents, 0)
        self.assertEqual(rep_ks.relevant_unknowns, ["rent_cents", "countable_resources_cents"])
        self.assertIn("countable_resources_cents", rep_cont.pruned_irrelevant_unknowns)
        _ = prune_open_world_unknowns

    def test_06_cross_program_dag_ir_recourse_and_fastapi_mcp_endpoints(self) -> None:
        # 1. Cross-program SSI -> TANF -> SNAP interaction on Jan 15, 2027 (CY2027 SSI $1,029 + PA Group 2 2p TANF $316 -> SNAP unearned $1,345!)
        dag_resp = self.client.post(
            "/api/v1/neurosymbolic/evaluate-dag",
            json={
                "jurisdiction": "pa",
                "as_of_date": "2027-01-15",
                "hh_size": 3,
                "has_elderly_or_disabled": True,
                "has_dependent_child": True,
                "ssi_aged_blind_disabled": 1,
                "ssi_member_wages_cents": 0,
                "other_household_wages_cents": 0,
                "base_other_unearned_cents": 0,
                "rent_cents": 90_000,
                "sua_cents": 88_700,
                "countable_resources_cents": 50_000,
            },
        )
        self.assertEqual(dag_resp.status_code, 200)
        dag_body = dag_resp.json()
        self.assertEqual(dag_body["step_values"]["ssi_monthly_benefit"], 102_900)
        self.assertEqual(dag_body["step_values"]["tanf_monthly_grant"], 31_600)
        self.assertEqual(dag_body["step_values"]["snap_total_unearned"], 134_500)
        self.assertGreater(dag_body["step_values"]["snap_monthly_allotment"], 0)

        # 2. FastAPI /api/v1/neurosymbolic/prune-unknowns & /prove-equivalence & /ir-recourse
        pr_resp = self.client.post(
            "/api/v1/neurosymbolic/prune-unknowns",
            json={
                "program": "SNAP",
                "members": [
                    {
                        "person_id": "p1",
                        "age": 35,
                        "is_primary_applicant": True,
                        "monthly_wages_cents": 550_000,
                        "monthly_unearned_income_cents": 0,
                    }
                ],
                "case": {
                    "jurisdiction": "ak",
                    "as_of_date": "2026-12-08",
                    "snap_allotment_region": "rural_2",
                },
            },
        )
        self.assertEqual(pr_resp.status_code, 200)
        self.assertEqual(pr_resp.json()["eligibility_modality"], "CERTAIN_INELIGIBLE")

        eq_resp = self.client.post(
            "/api/v1/neurosymbolic/prove-equivalence",
            json={"program": "SNAP", "jurisdiction": "hi", "as_of_date": "2026-12-08", "hh_size": 4},
        )
        self.assertEqual(eq_resp.status_code, 200)
        self.assertTrue(eq_resp.json()["equivalent"])

        spec_in, pvals_in = build_snap_rule_ir(self.repo, "in", date(2026, 12, 8), 1)
        rec_rep = solve_ir_unsat_core_and_recourse(
            spec_in,
            pvals_in,
            {
                "wages_cents": 100_000,
                "unearned_cents": 0,
                "rent_cents": 70_000,
                "sua_cents": 48_600,
                "medical_cents": 0,
                "dependent_care_cents": 0,
                "child_support_cents": 0,
                "countable_resources_cents": 340_000,  # $400 over Indiana's $3,000 resource limit!
                "internet_fee_stripped_cents": 0,
            },
        )
        self.assertEqual(rec_rep.solver_status, "UNSAT")
        self.assertEqual(rec_rep.violated_rule_ids, ["SNAP_RESOURCE_LIMIT"])
        self.assertTrue(rec_rep.recourse_feasible)
        self.assertEqual(rec_rep.recourse_deltas[0].variable, "countable_resources_cents")
        self.assertEqual(rec_rep.recourse_deltas[0].counterfactual_value, 300_000)

        # 3. Verify new MCP tools are registered
        tool_names = (
            {t.name for t in self.mcp._tool_manager.list_tools()}
            if hasattr(self.mcp, "_tool_manager")
            else {t["name"] for t in self.mcp.list_tools_payload()}
        )
        self.assertIn("prune_open_world_unknowns_mcp", tool_names)
        self.assertIn("evaluate_cross_program_dag_mcp", tool_names)


if __name__ == "__main__":
    unittest.main()
