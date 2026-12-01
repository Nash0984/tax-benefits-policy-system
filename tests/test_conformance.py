from __future__ import annotations

import io
import json
import os
import re
import unittest
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from policy_system.api_and_mcp import (
    EDITS_TURNED_OFF_MESSAGE,
    PhlReliefCompareRequest,
    PolicyService,
    create_app_and_mcp,
)
from policy_system.chat import ChatRequest
from policy_system.conformance import audit_vector_against_evaluator, load_conformance_vectors
from policy_system.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.main import main as cli_main
from policy_system.mcp_server import JsonRpcMCPServer
from policy_system.policy_authoring import EditsTurnedOffError
from policy_system.qc import (
    convert_pay_to_monthly_cents,
    run_pre_issuance_qc_check,
    sanitize_shelter_deduction_expenses,
)
from policy_system.repository import (
    ChapterRevisionDraft,
    ParameterRecord,
    PolicyRepository,
    compute_sha256_hex,
    quote_attests_value,
    verify_parameter_against_quote,
)
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import (
    ALLOW_EDITS_ENV_VAR,
    DEFAULT_CLAUDE_MODEL,
    PolicySystemSettings,
    load_settings,
)
from policy_system.staff_auth import StaffPrincipal, require_staff_principal
from policy_system.units import PersonFact, partition_household_units
from policy_system.verification import (
    clone_case_with_updates,
    prove_snap_denial_unsat_core,
    solve_snap_gross_income_cliff,
    verify_chapter_parameter_consistency,
)

ROOT_DIR = Path(__file__).resolve().parents[1]
SEED_SQL_PATH = ROOT_DIR / "src" / "policy_system" / "migrations" / "002_seed_programs.sql"
VECTORS_YAML_PATH = ROOT_DIR / "conformance" / "real_world_vectors.yaml"


class TestPrimarySourcePolicySystem(unittest.TestCase):
    """
    End-to-end verification suite compatible with both `pytest` and `python3 -m unittest`.
    Every expected figure is calculated by hand from primary statutory/agency sources
    with the step-by-step arithmetic documented inline.
    """

    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
        self.evaluator = MultiProgramEvaluator(self.repo)

    def test_cli_fails_closed_without_db_and_accepts_explicit_dev_flag(self) -> None:
        prev_db = os.environ.pop("DATABASE_URL", None)
        prev_dev = os.environ.pop("POLICY_SYSTEM_ALLOW_SEED_SQL_DEV", None)
        try:
            with self.assertRaisesRegex(RuntimeError, "POLICY_SYSTEM_DATABASE_URL and DATABASE_URL are not set"):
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

    def test_audit_logging_is_off_by_default_and_is_explicitly_opt_in(self) -> None:
        class RecordingCursor:
            def __init__(self) -> None:
                self.sql = ""
                self.params: tuple[Any, ...] = ()
                self.execute_count = 0

            def __enter__(self) -> RecordingCursor:
                return self

            def __exit__(self, *_: Any) -> None:
                return None

            def execute(self, sql: str, params: tuple[Any, ...]) -> None:
                self.sql = sql
                self.params = params
                self.execute_count += 1

            def fetchone(self) -> dict[str, str]:
                return {"event_id": "audit-id"}

        class RecordingConnection:
            def __init__(self) -> None:
                self.cursor_instance = RecordingCursor()

            def cursor(self, **_: Any) -> RecordingCursor:
                return self.cursor_instance

            def transaction(self) -> AbstractContextManager[None]:
                return nullcontext()

        values = {
            "workflow_role": "caseworker",
            "jurisdiction": "phl",
            "as_of_date": date(2026, 1, 1),
            "as_of_recorded": datetime(2026, 1, 1, tzinfo=UTC),
            "input_payload": {"ssn": "must-not-be-stored"},
            "decision_output": {"status": "VERIFIED", "household": "must-not-be-stored"},
            "citations_used": ["42 U.S.C. 401"],
        }
        conn = RecordingConnection()
        postgres_repo = PolicyRepository(conn)  # type: ignore[arg-type]
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("POLICY_SYSTEM_AUDIT_LOGGING", None)
            self.assertIsNone(postgres_repo.record_audit_event(**values))
            self.assertEqual(conn.cursor_instance.execute_count, 0)
            self.assertIsNone(self.repo.record_audit_event(**values))
            self.assertEqual(self.repo.audit_log, [])

        with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            self.assertEqual(postgres_repo.record_audit_event(**values), "audit-id")
            self.assertIn("input_payload", conn.cursor_instance.sql)
            self.assertIn("decision_output", conn.cursor_instance.sql)
            self.assertIn("must-not-be-stored", repr(conn.cursor_instance.params))

            memory_repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
            memory_id = memory_repo.record_audit_event(**values)
            self.assertEqual(memory_id, "audit-1")
            self.assertEqual(memory_repo.audit_log[0]["input_payload"], values["input_payload"])
            self.assertEqual(memory_repo.audit_log[0]["decision_output"], values["decision_output"])

    def test_all_seed_parameters_have_verified_quotes_hashes_and_unified_keys(self) -> None:
        self.assertGreaterEqual(len(self.repo.parameters), 300)
        for p_rec, eff_from, eff_to, _, _ in self.repo.parameters:
            ok, msg = verify_parameter_against_quote(p_rec)
            self.assertTrue(ok, msg)
            self.assertTrue(p_rec.source_url.startswith("https://"))
            self.assertEqual(p_rec.quote_sha256, compute_sha256_hex(p_rec.source_quote))
            self.assertIsNotNone(eff_to)
            assert eff_to is not None
            self.assertLess(eff_from, eff_to)

        # SNAP FY2026 [2025-10-01, 2026-10-01) & FY2027 [2026-10-01, 2027-10-01) share param names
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
        self.assertNotIn(("snap_max_allotment_cents", "hh_size:3"), fy26_keys)

        # Tax Year 2025 [2025-01-01, 2026-01-01) & TY2026 [2026-01-01, 2027-01-01) share param keys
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

    def test_seed_quotes_hold_source_words_not_code_labels(self) -> None:
        # A source_quote holds the words the source prints. A code-style key such as
        # "hh_size:1" or "(t1_5000)" inside a quote means the quote was made up.
        code_label = re.compile(r"\b[a-z_]+:[a-z0-9_]|\([a-z0-9]+_[a-z0-9_]+\)")
        labelled = {
            (p.chapter_id, p.param_key, p.dimension)
            for p, _, _, _, _ in self.repo.parameters
            if code_label.search(p.source_quote)
        }
        self.assertEqual(labelled, set())
        for p_rec, _, _, _, _ in self.repo.parameters:
            self.assertTrue(
                quote_attests_value(p_rec.source_quote, p_rec.value_int, p_rec.unit),
                f"{p_rec.param_key} ({p_rec.dimension}) value not in quote",
            )

    def test_texas_two_parent_limits_match_c_131_2(self) -> None:
        # Texas Works Handbook C-131.2, Two Parents column, family sizes 2 to 8.
        expected = {2: 16100, 3: 25100, 4: 28500, 5: 33200, 6: 36700, 7: 41200, 8: 44700}
        for chapter_id in (
            "20000000-0000-4000-8000-000000000019",
            "21000000-0000-4000-8000-000000000019",
        ):
            stored = {
                int(p.dimension.split(":")[1]): p.value_int
                for p, _, _, _, _ in self.repo.parameters
                if p.chapter_id == chapter_id and p.dimension.startswith("two_parent_hh:")
            }
            self.assertEqual(stored, expected)

    def test_seed_sources_use_primary_hosts(self) -> None:
        # fna.usda.gov is a misspelling of fns.usda.gov. kanw.org is a radio station, not a source
        # of law.
        pending_value_review: set[tuple[str, str]] = set()
        # A county page is not the source for a state rule.
        banned_hosts = ("fna.usda.gov", "kanw.org", "my.dpss.lacounty.gov")
        urls: list[tuple[tuple[str, str], str]] = [
            ((ch.chapter_id, "chapter"), ch.source_url) for ch, _, _ in self.repo.chapters
        ]
        urls += [
            ((p.chapter_id, p.param_key), p.source_url) for p, _, _, _, _ in self.repo.parameters
        ]
        offenders = {
            (row, url)
            for row, url in urls
            if any(host in url for host in banned_hosts) and row not in pending_value_review
        }
        self.assertEqual(offenders, set())
        self.assertFalse(any("fna.usda.gov" in url for _, url in urls))
        seed_text = SEED_SQL_PATH.read_text(encoding="utf-8")
        self.assertNotIn("fna.usda.gov", seed_text)
        self.assertNotIn("kanw.org", seed_text)
        self.assertNotIn("level='", seed_text)  # no cut-off query strings
        # uscode.house.gov now serves sections at /us/usc/t<title>/s<section>/. The old
        # view.xhtml addresses and point-in-time /us/usc/119-142/ paths return Page Not Found.
        self.assertNotIn("uscode.house.gov/view.xhtml", seed_text)
        self.assertNotRegex(seed_text, r"uscode\.house\.gov/us/usc/\d")

    def test_hand_worked_conformance_vectors(self) -> None:
        vectors = load_conformance_vectors(VECTORS_YAML_PATH)
        self.assertEqual(len(vectors), 13)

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

            elif vec.program == "EITC":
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
                    federal_income_tax_liability_cents=inp["federal_income_tax_liability_cents"],
                )
                ev = self.evaluator.evaluate_all(members, case)
                eitc_det = next(r for r in ev.results if r.program == "EITC")
                actc_det = next(r for r in ev.results if r.program == "Additional Child Tax Credit")
                state_det = next(
                    r for r in ev.results if r.program == "State Earned Income Tax Credit"
                )
                actual = {
                    "eitc_annual_cents": eitc_det.annual_amount_cents,
                    "actc_annual_cents": actc_det.annual_amount_cents,
                    "state_eitc_annual_cents": state_det.annual_amount_cents,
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

    def test_snap_fy2027_3_5_6_person_allotments_and_pa_479_case(self) -> None:
        # USDA FNS FY 2027 COLA memo ($0 net income -> 100% of maximum allotment):
        #   3 people = $808 (80800c), 5 people = $1,217 (121700c), 6 people = $1,463 (146300c)
        for hh_size, expected_cents in [(3, 80800), (5, 121700), (6, 146300)]:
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

        # Pennsylvania 3-person working family ($2,600 wages, $1,100 rent + $887 HSUA):
        #   $808 - ceil(0.30 * $1,094 = $328.20 -> $329) = $479 (47900c), NOT $476!
        pa3_members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=260000,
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
        pa3_case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=110000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        pa3_snap = next(
            r
            for r in self.evaluator.evaluate_all(pa3_members, pa3_case).results
            if r.program == "SNAP"
        )
        self.assertEqual(pa3_snap.monthly_amount_cents, 47900)

    def _liheap(self, jurisdiction: str, size: int, wages_cents: int, as_of: date):
        members = [
            PersonFact(
                person_id="p1",
                age=40,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=wages_cents,
                monthly_unearned_income_cents=0,
            )
        ] + [
            PersonFact(
                person_id=f"c{i}",
                age=6,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                purchases_and_prepares_together=True,
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            )
            for i in range(1, size)
        ]
        case = DwellingAndCaseFacts(
            jurisdiction=jurisdiction,
            as_of_date=as_of,
            monthly_rent_or_mortgage_cents=120000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        return next(
            r for r in self.evaluator.evaluate_all(members, case).results if r.program == "LIHEAP"
        )

    def test_liheap_ceiling_is_greater_of_150_percent_fpl_and_60_percent_smi(self) -> None:
        # 42 U.S.C. 8624(b)(2)(B). LIHEAP IM 2026-01 Attachment 4 (FY 2027): California 60% SMI
        # for 4 persons is $79,812 a year ($6,651 a month), above 150% of poverty.
        ca = self._liheap("ca", 4, 600000, date(2026, 11, 27))
        lines = {w.step: w.amount_cents for w in ca.worksheet}
        self.assertEqual(lines["liheap_smi_test"], 7981200 // 12)
        self.assertGreater(lines["liheap_smi_test"], lines["liheap_fpl_test"])
        self.assertEqual(lines["liheap_limit"], lines["liheap_smi_test"])
        self.assertEqual(ca.status, "ELIGIBLE")
        self.assertIn("60% of state median income", ca.reason)
        # New Mexico 8 persons: 60% SMI is $76,574 a year, below 150% of poverty.
        nm = self._liheap("nm", 8, 100000, date(2026, 11, 27))
        lines = {w.step: w.amount_cents for w in nm.worksheet}
        self.assertEqual(lines["liheap_smi_test"], 7657400 // 12)
        self.assertGreater(lines["liheap_fpl_test"], lines["liheap_smi_test"])
        self.assertEqual(lines["liheap_limit"], lines["liheap_fpl_test"])
        self.assertIn("150% of the poverty guideline", nm.reason)
        # FY 2026 uses LIHEAP IM 2025-02: Pennsylvania 60% SMI for 3 persons is $63,339.
        pa = self._liheap("pa", 3, 100000, date(2026, 3, 1))
        lines = {w.step: w.amount_cents for w in pa.worksheet}
        self.assertEqual(lines["liheap_smi_test"], 6333900 // 12)
        # Philadelphia inherits Pennsylvania's figure.
        phl = self._liheap("phl", 3, 100000, date(2026, 3, 1))
        self.assertEqual(
            {w.step: w.amount_cents for w in phl.worksheet}["liheap_smi_test"], 6333900 // 12
        )

    def test_dc_eitc_match_is_100_percent_for_2025_and_85_percent_for_2026(self) -> None:
        # DC Office of Tax and Revenue, DC EITC page: "For Tax Year 2025, the DC EITC equals
        # 100% of your federal EITC". D.C. Code 47-1806.04(f)(1)(B-2)(ii) sets 85% for tax
        # years 2026 through 2028.
        key = [("state_eitc_match_bps", "default")]
        ty2025 = self.repo.resolve_parameters("dc", date(2025, 6, 30), key)
        ty2026 = self.repo.resolve_parameters("dc", date(2026, 6, 30), key)
        self.assertEqual(ty2025[key[0]].value_int, 10000)
        self.assertEqual(ty2026[key[0]].value_int, 8500)

    def test_eitc_2026_no_child_vs_with_child_phaseouts_and_investment_cap(self) -> None:
        # 1a. MFJ, 0 children, ages 34 & 33, earning $24,000/yr ($2,000/mo), $0 investment income:
        #     Rev. Proc. 2025-32 sec. 4.06: max=$664, MFJ 0-kid start=$18,140, rate=7.65%.
        #     EIC Table [$24,000, $24,050) midpoint = $24,025.
        #     Excess = $24,025 - $18,140 = $5,885; reduction = $5,885 * 0.0765 = $450.2025.
        #     Credit = round_half_up($664 - $450.2025 = $213.7975) = $214 (21400c).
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
        self.assertEqual(eitc_mfj_0k.status, "ELIGIBLE")
        self.assertEqual(eitc_mfj_0k.annual_amount_cents, 21400)

        # 1b. Exact $12,200 investment income cap boundary (Rev. Proc. 2025-32 sec. 4.06):
        #     Wages = $12,000/yr ($1,000/mo) + investment income = $12,200 -> AGI = $24,200.
        #     Earned credit at $12,000 = $664; AGI EIC Table [$24,200, $24,250) midpoint = $24,225:
        #     ($24,225 - $18,140) * 0.0765 = $6,085 * 0.0765 = $465.5025;
        #     round_half_up($664 - $465.5025 = $198.4975) = $198 (19800c).
        mfj_exact_inv = [
            PersonFact(
                person_id="s1",
                age=34,
                is_primary_applicant=True,
                spouse_id="s2",
                monthly_wages_cents=100000,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=1220000,
            ),
            mfj_0k[1],
        ]
        eitc_inv_ok = next(
            r
            for r in self.evaluator.evaluate_all(mfj_exact_inv, case_2026).results
            if r.program == "EITC"
        )
        self.assertEqual(eitc_inv_ok.status, "ELIGIBLE")
        self.assertEqual(eitc_inv_ok.annual_amount_cents, 19800)

        # Exceeding $12,200 cap by $1 ($12,201 = 1220100c, AGI $24,201 < $26,820) -> INELIGIBLE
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

        # 2. Single filer, 0 children, age 30, earning $15,000/yr ($1,250/mo):
        #    Rev. Proc. 2025-32 § 4.06: max=$664, other no-child phaseout start=$10,860, rate=7.65%.
        #    EIC Table [$15,000, $15,050) midpoint = $15,025.
        #    Excess = $15,025 - $10,860 = $4,165; reduction = $4,165 * 0.0765 = $318.6225.
        #    Credit = round_half_up($664 - $318.6225 = $345.3775) = $345 (34500c).
        single_0k = [
            PersonFact(
                person_id="s1",
                age=30,
                is_primary_applicant=True,
                monthly_wages_cents=125000,
                monthly_unearned_income_cents=0,
            )
        ]
        eitc_single_0k = next(
            r
            for r in self.evaluator.evaluate_all(single_0k, case_2026).results
            if r.program == "EITC"
        )
        self.assertEqual(eitc_single_0k.annual_amount_cents, 34500)

        # 3. MFJ, 2 children, earning $36,000/yr ($3,000/mo):
        #    Rev. Proc. 2025-32 sec. 4.06: max=$7,316, MFJ child start=$31,160, rate=21.06%.
        #    EIC Table [$36,000, $36,050) midpoint = $36,025.
        #    Excess = $36,025 - $31,160 = $4,865; reduction = $4,865 * 0.2106 = $1,024.569.
        #    Credit = round_half_up($7,316 - $1,024.569 = $6,291.431) = $6,291 (629100c).
        mfj_2k = [
            PersonFact(
                person_id="s1",
                age=34,
                is_primary_applicant=True,
                spouse_id="s2",
                monthly_wages_cents=300000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="s2",
                age=33,
                spouse_id="s1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=7,
                parent_ids=["s1", "s2"],
                claimed_as_dependent_by="s1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c2",
                age=4,
                parent_ids=["s1", "s2"],
                claimed_as_dependent_by="s1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        eitc_mfj_2k = next(
            r for r in self.evaluator.evaluate_all(mfj_2k, case_2026).results if r.program == "EITC"
        )
        self.assertEqual(eitc_mfj_2k.annual_amount_cents, 629100)

    def test_nyc_eitc_transition_ramp_and_phl_loop_ami_and_tax_rules(self) -> None:
        # NYC ramp at $6,000/yr ($500/mo), HoH with 1 child:
        #   Federal EITC: [$6,000, $6,050) midpoint $6,025 * 34% = $2,048.50 -> $2,049 (204900c).
        #   NYC Worksheet C rate: 0.30 - round((6000 - 4999) * 0.00002, 4) = 0.30 - 0.0200 = 28.00%.
        #   NYS (30% * $2,049 = $614.70) + NYC (28% * $2,049 = $573.72) = $1,188.42 (118842c).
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
        fed_eitc = next(r for r in nyc_ev.results if r.program == "EITC")
        ny_nyc_eitc = next(
            r for r in nyc_ev.results if r.program == "State Earned Income Tax Credit"
        )
        self.assertEqual(fed_eitc.annual_amount_cents, 204900)
        self.assertEqual(ny_nyc_eitc.annual_amount_cents, 118842)

        # Philadelphia LOOP: 1-person 120% AMI limit = $103,050; must be current on taxes or in OOPA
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
                monthly_wages_cents=500000,  # $60,000/yr <= $103,050
                monthly_unearned_income_cents=0,
            )
        ]
        # Delinquent taxes without OOPA -> INELIGIBLE
        loop_delinq = next(
            r
            for r in self.evaluator.evaluate_all(owner_ok_inc, base_loop_case).results
            if r.program == "Philadelphia Longtime Owner Occupants Program"
        )
        self.assertEqual(loop_delinq.status, "INELIGIBLE")

        # Current taxes, but income $108,000/yr ($9,000/mo) > $103,050 1p 120% AMI -> INELIGIBLE
        owner_high_inc = [
            PersonFact(
                person_id="p1",
                age=58,
                is_primary_applicant=True,
                monthly_wages_cents=900000,
                monthly_unearned_income_cents=0,
            )
        ]
        case_tax_ok = clone_case_with_updates(
            base_loop_case, real_estate_taxes_current_or_in_payment_agreement=True
        )
        loop_over_ami = next(
            r
            for r in self.evaluator.evaluate_all(owner_high_inc, case_tax_ok).results
            if r.program == "Philadelphia Longtime Owner Occupants Program"
        )
        self.assertEqual(loop_over_ami.status, "INELIGIBLE")

    def test_fiscal_year_snap_qc_tolerance_58_vs_59_and_formal_proofs(self) -> None:
        # USDA FNS SNAP QC Error Tolerance:
        #   FY2026 (2026-06-15): $58.00 (5800c) per PM 25-04
        #   FY2027 (2026-11-27): $59.00 (5900c) per PM 26-05
        # A $58.50 (5850c) variance ($2,658.50 vs $2,600.00) must HOLD in FY2026 & CLEAR in FY2027!
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=260000,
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
        ev_fy26 = self.evaluator.evaluate_all(
            members,
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=date(2026, 6, 15),
                monthly_rent_or_mortgage_cents=110000,
                has_heating_cooling_or_liheap_gt_20=True,
            ),
        )
        qc_fy26 = run_pre_issuance_qc_check(
            self.repo, ev_fy26, external_wage_match_cents=265850
        )
        self.assertEqual(qc_fy26.tolerance_threshold_cents, 5800)
        self.assertEqual(qc_fy26.disposition, "HOLD_FOR_SUPERVISOR_REVIEW")

        ev_fy27 = self.evaluator.evaluate_all(
            members,
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=date(2026, 11, 27),
                monthly_rent_or_mortgage_cents=110000,
                has_heating_cooling_or_liheap_gt_20=True,
            ),
        )
        qc_fy27 = run_pre_issuance_qc_check(
            self.repo, ev_fy27, external_wage_match_cents=265850
        )
        self.assertEqual(qc_fy27.tolerance_threshold_cents, 5900)
        self.assertEqual(qc_fy27.disposition, "CLEARED_FOR_ISSUANCE")

        # Formal QF_LIA UNSAT core and exact 1-cent cliff proofs
        tx_case = DwellingAndCaseFacts(
            jurisdiction="tx",
            as_of_date=date(2026, 11, 27),
            monthly_rent_or_mortgage_cents=110000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        tx_high_members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=320000,
                monthly_unearned_income_cents=0,
            ),
            members[1],
            members[2],
        ]
        proof = prove_snap_denial_unsat_core(self.repo, tx_high_members, tx_case)
        self.assertEqual(proof.solver_status, "UNSAT")
        self.assertIn("SNAP_GROSS_INCOME_LIMIT", proof.violated_rule_ids)

        pa_case = clone_case_with_updates(tx_case, jurisdiction="pa")
        cliff = solve_snap_gross_income_cliff(self.repo, tx_high_members, pa_case)
        self.assertTrue(cliff.currently_eligible)
        # Hand-worked PA 3p SNAP 1-cent cliff (FY2027):
        # 200% FPL gross limit = $4,554.00 (455400c); 100% FPL net limit = $2,277.00 (227700c).
        # At wages W = $3,824.58 (382458c):
        #   20% earned deduction = floor(382458 * 0.20) = 76491c;
        #   adjusted = (382458 - 76491) - 21700 = 284267c;
        #   50% adjusted = 284267 // 2 = 142133c;
        #   shelter = 110000c rent + 88700c PA HSUA = 198700c;
        #   excess shelter = 198700 - 142133 = 56567c (< 76900c cap);
        #   net income = 284267 - 56567 = 227700c == 100% FPL!
        # At W = $3,824.59 (382459c), net income = 227702c > 227700c -> INELIGIBLE.
        # Safe headroom = 382458 - 320000 = 62458c ($624.58); cliff trigger = 382459c ($3,824.59).
        self.assertEqual(cliff.max_safe_additional_wages_cents, 62458)
        self.assertEqual(cliff.cliff_trigger_monthly_wages_cents, 382459)
        self.assertEqual(cliff.binding_constraint, "SNAP_NET_INCOME_LIMIT")

        # Pay conversion ($1,488.37 * 2.15 = $3,199.9955 -> floor 319999c) & internet fee exclusion
        conv_res = convert_pay_to_monthly_cents(148837, "biweekly")
        self.assertEqual(conv_res.monthly_converted_cents, 319999)
        san_res = sanitize_shelter_deduction_expenses(110000, internet_fee_cents=7999)
        self.assertEqual(san_res.countable_shelter_cents, 110000)
        cons_res = verify_chapter_parameter_consistency({"snap_gross_limit_bps": 9500})
        self.assertFalse(cons_res.is_consistent)

    def test_unmarried_cohabiting_parents_unit_split(self) -> None:
        members = [
            PersonFact(
                person_id="parent_a",
                age=29,
                is_primary_applicant=True,
                purchases_and_prepares_together=False,
            ),
            PersonFact(person_id="parent_b", age=31, purchases_and_prepares_together=True),
            PersonFact(
                person_id="child_1",
                age=6,
                parent_ids=["parent_a", "parent_b"],
                claimed_as_dependent_by="parent_a",
            ),
        ]
        units = partition_household_units(members)
        self.assertEqual(units.snap_member_ids, ["child_1", "parent_a", "parent_b"])
        self.assertEqual(units.irs_filing_status, "head_of_household")
        self.assertEqual(units.irs_filer_ids, ["parent_a"])
        self.assertEqual(units.irs_qualifying_child_ids, ["child_1"])

    def test_household_check_runs_without_tax_consent(self) -> None:
        service = PolicyService(self.repo, settings=PolicySystemSettings())
        app, _ = create_app_and_mcp(lambda: service)
        client = TestClient(app)
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                purchases_and_prepares_together=True,
                monthly_wages_cents=200000,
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
        ]
        case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            monthly_rent_or_mortgage_cents=90000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        self.assertFalse(case.irc_7216_consent_signed)
        res = client.post(
            "/api/v1/evaluate",
            json={"members": jsonable_encoder(members), "case": jsonable_encoder(case)},
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        cards = {c["program"]: c for c in body["program_cards"]}
        # Benefit results still come back.
        self.assertEqual(cards["SNAP"]["status"], "ELIGIBLE")
        self.assertGreater(body["combined_monthly_support_cents"], 0)
        # Only the free tax help step waits on the signed form.
        vita = cards["VITA"]
        self.assertEqual(vita["status"], "CONSENT_REQUIRED")
        self.assertEqual(vita["badge_text"], "Needs more information")
        self.assertTrue(
            vita["explanation"].startswith(
                "Needs more information: confirm the client signed the consent form"
            )
        )
        self.assertIn("confirm the client signed the IRS consent form", body["next_best_action"])

        # The screener does not tick the consent box for the user.
        page = client.get("/screener").text
        self.assertIn('<input type="checkbox" id="sc-consent" aria-describedby', page)
        self.assertNotRegex(page, r'id="sc-consent"[^>]*checked')
        self.assertIn("I confirm the client signed the IRS consent form", page)

    def test_public_copy_is_read_only_unless_edits_are_turned_on(self) -> None:
        prev = os.environ.pop(ALLOW_EDITS_ENV_VAR, None)
        try:
            self.assertFalse(load_settings().allow_edits)
            for raw, expected in (("1", True), ("true", True), ("TRUE", True), ("0", False)):
                os.environ[ALLOW_EDITS_ENV_VAR] = raw
                self.assertEqual(load_settings().allow_edits, expected, raw)
        finally:
            os.environ.pop(ALLOW_EDITS_ENV_VAR, None)
            if prev is not None:
                os.environ[ALLOW_EDITS_ENV_VAR] = prev

        draft = ChapterRevisionDraft(
            slug="pa-snap-bbce-200",
            program="SNAP",
            jurisdiction_code="pa",
            citation="55 Pa. Code § 501.7 (Read-only gate test)",
            title="Pennsylvania SNAP gross income limit (read-only gate test)",
            effective_from=date(2026, 10, 1),
            effective_to=date(2027, 10, 1),
            public_summary="Pennsylvania applies a 200% FPIG gross income limit.",
            practitioner_guide="Apply the 200% FPIG gross limit.",
            verbatim_authority=(
                "Most households must pass a gross income limit less than or equal "
                "to 200% of the Federal Poverty Income Guidelines (FPIG)."
            ),
            source_url="https://www.pa.gov/agencies/dhs/resources/snap",
        )
        before = self.repo.get_chapter_by_slug("pa-snap-bbce-200", date(2026, 11, 29), "pa")
        assert before is not None

        # Default: writes are off. The endpoint refuses, the service refuses, nothing changes.
        off_svc = PolicyService(self.repo, settings=PolicySystemSettings())
        off_app, _ = create_app_and_mcp(lambda: off_svc)
        off_app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="policy-owner", role="owner", organization_id="org-test"
        )
        off = TestClient(off_app)
        self.assertEqual(
            off.get("/api/v1/studio/status").json(),
            {
                "edits_allowed": False,
                "owner_required": True,
                "message": EDITS_TURNED_OFF_MESSAGE,
            },
        )
        res = off.post(
            "/api/v1/studio/chapters",
            json={
                "draft": jsonable_encoder(draft),
                "candidate_params": {"snap_gross_limit_bps": 20000},
            },
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"], "Proposing rule changes is turned off on this copy.")
        self.assertEqual(
            off.post("/api/v1/studio/chapters", json=jsonable_encoder(draft)).status_code, 403
        )
        with self.assertRaises(EditsTurnedOffError):
            off_svc.publish_revision(draft)
        after = self.repo.get_chapter_by_slug("pa-snap-bbce-200", date(2026, 11, 29), "pa")
        assert after is not None
        self.assertEqual(after.chapter_id, before.chapter_id)
        self.assertEqual(after.citation, before.citation)

        # The page says so at the top and disables the save button.
        page = off.get("/studio").text
        self.assertIn('id="edits-off-notice"', page)
        self.assertIn("Proposing rule changes is turned off on this copy.", page)
        self.assertIn("POLICY_SYSTEM_ALLOW_EDITS=1", page)
        self.assertIn('id="btn-publish" disabled', page)
        self.assertNotIn("<!-- EDITS_OFF_NOTICE -->", page)
        self.assertLess(page.index('id="edits-off-notice"'), page.index('id="studio-form"'))
        # Nothing saves here, so the warning about saved versions is left out.
        self.assertNotIn('id="edits-on-notice"', page)

        # The check step never saves, so it stays available on a read-only copy.
        failing = off.post(
            "/api/v1/studio/check", json={"candidate_params": {"snap_gross_limit_bps": 9000}}
        )
        self.assertEqual(failing.status_code, 200)
        self.assertFalse(failing.json()["is_consistent"])
        self.assertTrue(failing.json()["violations"])
        passing = off.post(
            "/api/v1/studio/check", json={"candidate_params": {"snap_gross_limit_bps": 20000}}
        )
        self.assertTrue(passing.json()["is_consistent"])

        # The MCP server exposes no tool that saves.
        _, off_mcp = create_app_and_mcp(lambda: off_svc)
        if isinstance(off_mcp, JsonRpcMCPServer):
            tool_names = {t["name"] for t in off_mcp.list_tools_payload()}
            self.assertFalse(any("publish" in n or "revision" in n for n in tool_names))

        # Turned on explicitly: no notice, button enabled, the save goes through.
        on_svc = PolicyService(self.repo, settings=PolicySystemSettings(allow_edits=True))
        on_app, _ = create_app_and_mcp(lambda: on_svc)
        on_app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="policy-owner", role="owner", organization_id="org-test"
        )
        on = TestClient(on_app)
        self.assertTrue(on.get("/api/v1/studio/status").json()["edits_allowed"])
        on_page = on.get("/studio").text
        self.assertNotIn('id="edits-off-notice"', on_page)
        self.assertIn('id="edits-on-notice"', on_page)
        self.assertIn('<button type="button" id="btn-publish">', on_page)
        saved = on.post("/api/v1/studio/chapters", json=jsonable_encoder(draft))
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["citation"], "55 Pa. Code § 501.7 (Read-only gate test)")

    def test_multipage_ui_mcp_jsonrpc_and_bitemporal_revisions(self) -> None:
        # This test saves a revision, so it turns rule changes on explicitly.
        service = PolicyService(self.repo, settings=PolicySystemSettings(allow_edits=True))
        app, mcp_srv = create_app_and_mcp(lambda: service)
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="policy-owner", role="owner", organization_id="org-test"
        )
        client = TestClient(app)

        # Verify all 6 multi-page UI routes, their shared shell and task-named navigation
        page_headings = {
            "/": "Check tax and benefit rules, with the source for every figure",
            "/screener": "Check what a household may qualify for",
            "/chat": "Ask a policy question",
            "/navigator": "Look up a rule",
            "/rule-map": "Compare a program between two dates",
            "/studio": "Propose a rule change",
        }
        nav_labels = (
            "Check a household",
            "Ask a policy question",
            "Look up a rule",
            "Compare years",
            "Propose a rule change",
            "About and sources",
        )
        for route, heading in page_headings.items():
            res = client.get(route)
            self.assertEqual(res.status_code, 200, f"Route {route} failed")
            html = res.text
            self.assertIn("Living Policy Manual", html)
            self.assertIn('<html lang="en">', html)
            self.assertIn('href="#main-content">Skip to main content</a>', html)
            self.assertIn('<main id="main-content"', html)
            self.assertEqual(html.count("<h1>"), 1, f"{route} must have one h1")
            self.assertIn(f"<h1>{heading}</h1>", html)
            for label in nav_labels:
                self.assertIn(f">{label}</a>", html)
            if route != "/":
                self.assertIn(f'<a href="{route}" aria-current="page">', html)
            self.assertIn("not a government website", html)
            # Standalone: no scripts or styles from other sites.
            self.assertNotRegex(html, r'<(script|link)[^>]+(src|href)="https?://')
            for banned in ("Maryland", "synthetic", "tenant", "Bi-Temporal", "QF_LIA Consistency"):
                self.assertNotIn(banned, html, f"{route} contains '{banned}'")

        css_res = client.get("/static/styles.css")
        self.assertEqual(css_res.status_code, 200)
        self.assertIn("text/css", css_res.headers["content-type"])

        js_res = client.get("/static/common.js")
        self.assertEqual(js_res.status_code, 200)
        self.assertIn("javascript", js_res.headers["content-type"])
        # Source links only render web addresses, never "javascript:" ones.
        self.assertIn("/^https?:\\/\\//i.test(String(url))", js_res.text)

        # Provenance summary confirms 100% quote verification & claude-sonnet-5-5 default
        prov_res = client.get("/api/v1/manual/provenance", params={"as_of": "2026-11-29"})
        self.assertEqual(prov_res.status_code, 200)
        prov = prov_res.json()
        self.assertTrue(prov["all_quotes_verified"])
        self.assertEqual(prov["default_claude_model"], "claude-sonnet-5-5")

        # Philadelphia 10-year Homestead vs LOOP comparison with LOOP 120% AMI & tax compliance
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
        self.assertEqual(phl_res.status_code, 200)
        phl_body = phl_res.json()
        self.assertTrue(phl_body["mutually_exclusive_verified"])
        # Homestead 10yr: 10 * ($100,000 * 1.3998%) = $13,998.00 (1399800c)
        # LOOP 10yr: locked = $300,000; reduction = $150,000 * 1.3998% * 10 = $20,997.00 (2099700c)
        self.assertEqual(phl_body["homestead_10yr_savings_cents"], 1399800)
        self.assertEqual(phl_body["loop_10yr_savings_cents"], 2099700)
        self.assertEqual(
            phl_body["recommended_program"], "Philadelphia Longtime Owner Occupants Program"
        )

        # Bi-temporal Policy Studio revision preserves historical citation
        before_ts = datetime(2026, 6, 1, tzinfo=UTC)
        rev_res = client.post(
            "/api/v1/studio/chapters",
            json=jsonable_encoder(
                ChapterRevisionDraft(
                    slug="pa-snap-bbce-200",
                    program="SNAP",
                    jurisdiction_code="pa",
                    citation="55 Pa. Code § 501.7 (Updated Ops Bulletin)",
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
        curr = self.repo.get_chapter_by_slug("pa-snap-bbce-200", date(2026, 11, 29), "phl")
        assert hist is not None and curr is not None
        self.assertIn("PA DHS Heating SUA Schedule", hist.citation)
        self.assertEqual(curr.citation, "55 Pa. Code § 501.7 (Updated Ops Bulletin)")

        # Exercise JSON-RPC 2.0 MCP Server over streams when JsonRpcMCPServer is active
        if isinstance(mcp_srv, JsonRpcMCPServer):
            in_buf = io.StringIO(
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                + "\n"
                + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                + "\n"
                + json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "search_living_policy_manual",
                            "arguments": {
                                "query": "SNAP allotment",
                                "jurisdiction": "pa",
                                "as_of_date": "2026-11-29",
                            },
                        },
                    }
                )
                + "\n"
            )
            out_buf = io.StringIO()
            mcp_srv.serve_streams(in_buf, out_buf)
            responses = [
                json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()
            ]
            self.assertEqual(len(responses), 3)
            self.assertEqual(responses[0]["result"]["serverInfo"]["version"], "2.0.0")
            self.assertEqual(len(responses[1]["result"]["tools"]), 4)
            self.assertFalse(responses[2]["result"]["isError"])

    def test_chat_quote_check_blocks_table_vs_quote_mismatch_and_settings(self) -> None:
        # 1. Default Claude model setting is claude-sonnet-5-5 and overridable via env
        self.assertEqual(DEFAULT_CLAUDE_MODEL, "claude-sonnet-5-5")
        self.assertEqual(load_settings().default_claude_model, "claude-sonnet-5-5")
        prev_model = os.environ.get("POLICY_SYSTEM_CLAUDE_MODEL")
        try:
            os.environ["POLICY_SYSTEM_CLAUDE_MODEL"] = "claude-sonnet-custom-test"
            self.assertEqual(load_settings().default_claude_model, "claude-sonnet-custom-test")
        finally:
            if prev_model is not None:
                os.environ["POLICY_SYSTEM_CLAUDE_MODEL"] = prev_model
            else:
                os.environ.pop("POLICY_SYSTEM_CLAUDE_MODEL", None)

        # 2. Prove Policy Chat tests numbers against source_quote, NOT merely against value_int!
        #    Simulate a corrupted database row where value_int was changed to 80500 ($805) while
        #    source_quote truthfully reads "$808" (with valid SHA-256 of that quote).
        #    Even if an LLM repeats "$805" matching value_int, verify_answer_entailment blocks it!
        tampered_repo = SeedSqlMemoryRepository(SEED_SQL_PATH)
        new_params = []
        for p_rec, s_dt, e_dt, r_s, r_e in tampered_repo.parameters:
            if (
                p_rec.param_key == "max_allotment_cents"
                and p_rec.dimension == "hh_size:3"
                and s_dt == date(2026, 10, 1)
            ):
                corrupted = ParameterRecord(
                    param_id=p_rec.param_id,
                    chapter_id=p_rec.chapter_id,
                    jurisdiction_code=p_rec.jurisdiction_code,
                    param_key=p_rec.param_key,
                    dimension=p_rec.dimension,
                    value_int=80500,  # Wrong table number ($805)
                    unit=p_rec.unit,
                    effective_from=p_rec.effective_from,
                    effective_to=p_rec.effective_to,
                    citation=p_rec.citation,
                    source_quote=p_rec.source_quote,  # Real FNS quote says $808!
                    source_url=p_rec.source_url,
                    checked_date=p_rec.checked_date,
                    quote_sha256=p_rec.quote_sha256,
                )
                self.assertFalse(verify_parameter_against_quote(corrupted)[0])
                new_params.append((corrupted, s_dt, e_dt, r_s, r_e))
            else:
                new_params.append((p_rec, s_dt, e_dt, r_s, r_e))
        tampered_repo.parameters = new_params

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
        self.assertFalse(blocked_turn.entailment_check.passed)
        self.assertIn("$805", blocked_turn.entailment_check.unverified_figures)
        self.assertGreaterEqual(len(blocked_turn.entailment_check.quote_failed_parameters), 1)

        # 3. Clean repository: corpus-driven search handles out-of-corpus queries & SSN blocking
        clean_svc = PolicyService(self.repo)
        app, _ = create_app_and_mcp(lambda: clean_svc)
        client = TestClient(app)

        ssn_res = client.post(
            "/api/v1/chat",
            json={"message": "Check SNAP for SSN 123-45-6789", "jurisdiction": "pa"},
        )
        self.assertEqual(ssn_res.status_code, 400)
        self.assertIn("SSN_INPUT_BLOCKED", ssn_res.json()["detail"])

        unmodeled_res = client.post(
            "/api/v1/chat",
            json={
                "message": "Does money from selling cryptocurrency count as SNAP income?",
                "jurisdiction": "pa",
                "as_of_date": "2026-11-29",
            },
        )
        self.assertEqual(unmodeled_res.status_code, 200)
        self.assertEqual(unmodeled_res.json()["status"], "NO_VERIFIED_AUTHORITY")
        self.assertGreaterEqual(len(unmodeled_res.json()["nearest_background_sources"]), 1)

        # Rule map compares FY2027 (2026-11-29) vs FY2026 (2026-06-15) SNAP benefits ($479 vs $446)
        rm_res = client.post(
            "/api/v1/manual/rule-map",
            json={
                "program": "SNAP",
                "jurisdiction": "pa",
                "as_of_date": "2026-11-29",
                "compare_as_of_date": "2026-06-15",
                "members": jsonable_encoder(
                    [
                        PersonFact(
                            person_id="p1",
                            age=34,
                            is_primary_applicant=True,
                            purchases_and_prepares_together=True,
                            monthly_wages_cents=260000,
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
                ),
                "case": jsonable_encoder(
                    DwellingAndCaseFacts(
                        jurisdiction="pa",
                        as_of_date=date(2026, 11, 29),
                        monthly_rent_or_mortgage_cents=110000,
                        has_heating_cooling_or_liheap_gt_20=True,
                    )
                ),
            },
        )
        self.assertEqual(rm_res.status_code, 200)
        # Every Compare years step shows the date its source quote was checked.
        self.assertTrue(all(n["checked_date"] for n in rm_res.json()["nodes"]))
        rm_body = rm_res.json()
        self.assertEqual(rm_body["headline_benefit_display"], "$479.00/mo")
        self.assertEqual(rm_body["compare_benefit_display"], "$446.00/mo")


if __name__ == "__main__":
    unittest.main()
