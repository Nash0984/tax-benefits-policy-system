from __future__ import annotations

import ast
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.notices.draft_translation import REASONS, translate_reason
from policy_system.work_a_case.notices.notice_drafts import (
    NoticeDraftRequest,
    generate_notice_draft,
)

RULE_MODULES = sorted(Path("src/policy_system/decide_eligibility/rules").glob("*.py"))


class NoticeLanguageTests(unittest.TestCase):
    def test_all_static_engine_reasons_have_a_translation(self) -> None:
        def reasons(node: ast.AST) -> list[str]:
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return [node.value]
            if isinstance(node, ast.IfExp):
                return reasons(node.body) + reasons(node.orelse)
            if isinstance(node, ast.BoolOp):
                return [text for value in node.values for text in reasons(value)]
            return []

        strings = []
        nodes = [
            node for path in RULE_MODULES for node in ast.walk(ast.parse(path.read_text()))
        ]
        for node in nodes:
            if isinstance(node, ast.keyword) and node.arg == "reason":
                strings.extend(reasons(node.value))
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in {"reason", "msg"}
                for target in node.targets
            ):
                strings.extend(reasons(node.value))
        self.assertGreater(len(strings), 80)
        for text in strings:
            with self.subTest(reason=text):
                self.assertTrue(translate_reason(text))

    def test_dynamic_reasons_preserve_dates_amounts_and_numeric_identifiers(self) -> None:
        for reason in (
            "No verified parameters in repository for 'pa' on 2026-12-01: "
            "fpl_100_monthly_cents (hh_size:8)",
            "Household meets the LIHEAP income ceiling set by 150% FPL.",
            "Gross income exceeds the LIHEAP ceiling set by 60% SMI.",
            "Stacks 30% NYS EITC with 15.25% sliding-scale NYC EITC.",
            "Unknown jurisdiction code 'unknown'.",
            "Other children in the home qualify for Medicaid. "
            "Children under age 19 meet the jurisdiction CHIP MAGI income limit.",
            "Household meets statutory Summer EBT eligibility criteria in pa.",
            "Household failed Basic Health Program guard(s): BHP_ABOVE_MEDICAID_GATE.",
            "Household qualifies for $1,308.28/mo TANF cash grant.",
            "Qualifies for $1,091.40/mo net CCDF subsidy (after $55.60/mo family co-payment).",
            "Child care help pays for child care a parent needs for work or training. "
            "Enter the monthly child care cost to see what it could pay.",
            "Qualifies for 100% PA Schedule SP Tax Forgiveness ($368.00 PA tax forgiven).",
            "Qualifies via PA Schedule SP for 1.50% Philadelphia Wage Tax rate "
            "($268.20 annual refund).",
        ):
            self.assertTrue(translate_reason(reason))
        with self.assertRaises(ValueError):
            translate_reason("A new rule explanation without a reviewed translation.")

    def test_translation_rejects_a_dropped_legal_citation(self) -> None:
        reason = "Rental or K-1 income is Out of Scope under IRS Publication 4012."
        translation = (
            "Los ingresos de alquiler o K-1 est\u00e1n fuera del alcance "
            "de la publicaci\u00f3n 4012."
        )
        with patch.dict(REASONS, {reason: translation}):
            with self.assertRaisesRegex(ValueError, "citations"):
                translate_reason(reason)

    def test_bilingual_drafts_keep_identical_engine_facts_and_citations(self) -> None:
        repo = SeedSqlMemoryRepository()
        request = NoticeDraftRequest(
            program="SNAP",
            members=[PersonFact(person_id="p1", age=35, monthly_wages_cents=100000,
                                is_primary_applicant=True, purchases_and_prepares_together=True,
                                monthly_unearned_income_cents=0, is_irs_filer=True)],
            case=DwellingAndCaseFacts(
                jurisdiction="pa", as_of_date=date(2026, 11, 30),
                monthly_rent_or_mortgage_cents=50000,
                has_heating_cooling_or_liheap_gt_20=True,
            ),
        )
        english = generate_notice_draft(repo, request)
        for language, versions in (("es", 1), ("bilingual", 2)):
            draft = generate_notice_draft(repo, request.model_copy(update={"language": language}))
            self.assertEqual(len(draft.versions), versions)
            self.assertEqual(draft.result, english.result)
            self.assertEqual(draft.worksheet, english.worksheet)
            self.assertEqual(draft.citations, english.citations)
            self.assertEqual(draft.missing_facts, english.missing_facts)
            self.assertEqual(draft.notice_status, "DRAFT_ONLY_NOT_AN_AGENCY_NOTICE")
            self.assertEqual(draft.versions[-1]["language"], "es")
            self.assertIn("No es una decisi\u00f3n", draft.versions[-1]["explanation"])

    def test_missing_authority_is_not_a_denial_in_spanish(self) -> None:
        repo = SeedSqlMemoryRepository()
        request = NoticeDraftRequest(
            program="SNAP", language="es",
            members=[PersonFact(person_id="p1", age=35, monthly_wages_cents=0,
                                is_primary_applicant=True, purchases_and_prepares_together=True,
                                monthly_unearned_income_cents=0)],
            case=DwellingAndCaseFacts(
                jurisdiction="pa", as_of_date=date(2099, 1, 1),
                monthly_rent_or_mortgage_cents=0,
                has_heating_cooling_or_liheap_gt_20=False,
            ),
        )
        draft = generate_notice_draft(repo, request)
        self.assertEqual(draft.result, "NO_VERIFIED_AUTHORITY")
        self.assertIn("No hay una fuente", draft.title)
        self.assertNotIn("deneg", draft.explanation.lower())

    def test_actual_program_explanations_translate_across_seed_jurisdictions(self) -> None:
        repo = SeedSqlMemoryRepository()
        members = [
            PersonFact(person_id="adult", age=35, is_primary_applicant=True,
                       purchases_and_prepares_together=True, is_irs_filer=True,
                       monthly_wages_cents=100000, monthly_unearned_income_cents=0,
                       annual_earned_income_cents=1200000, annual_investment_income_cents=0),
            PersonFact(person_id="child", age=8, parent_ids=["adult"],
                       claimed_as_dependent_by="adult", purchases_and_prepares_together=True,
                       monthly_wages_cents=0, monthly_unearned_income_cents=0),
        ]
        for jurisdiction in ("pa", "phl", "ny", "nyc", "ca", "va", "dc", "nm", "tx", "pr"):
            for year in (2025, 2026):
                case = DwellingAndCaseFacts(
                    jurisdiction=jurisdiction, as_of_date=date(year, 11, 30),
                    monthly_rent_or_mortgage_cents=50000,
                    has_heating_cooling_or_liheap_gt_20=True,
                    countable_resources_cents=0,
                )
                for result in MultiProgramEvaluator(repo).evaluate_all(members, case).results:
                    with self.subTest(jurisdiction=jurisdiction, year=year, program=result.program):
                        self.assertTrue(translate_reason(result.reason))
