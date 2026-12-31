"""Regression tests for Batch A legal, compliance, and resident-safety copy and gates."""

from __future__ import annotations

import unittest
from datetime import date

from fastapi.testclient import TestClient

from policy_system.check_documents.document_extraction import _build_cure_notice
from policy_system.check_documents.documents import (
    PreClassifiedDocument,
    build_required_documents_checklist,
    map_confirmed_documents_to_case,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    ProgramDetermination,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.oracle import (
    OracleCallerContext,
    OracleProveRequest,
    OracleSigningKeyManager,
    prove_and_notice_bundle,
)
from policy_system.decide_eligibility.verification.prover_models import (
    AbductiveRecourseAction,
    DocumentSufficiencyProof,
    ProgramProofVerdict,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.site_pages import TEMPLATES_DIR
from policy_system.work_a_case.notices.generator import (
    _TEMPLATES_ES,
    generate_statutory_notice,
    lint_notice_text,
    render_template_placeholders,
)
from policy_system.work_a_case.tax_consent import (
    REV_PROC_2013_14_MANDATORY_NOTICES,
    IRC7216ConsentRequest,
)


class TestBatchALegalComplianceCopy(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()
        cls.svc = PolicyService(cls.repo)
        cls.app, _ = create_app_and_mcp(lambda: cls.svc)
        cls.client = TestClient(cls.app)

    def _sample_household(self) -> list[PersonFact]:
        return [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=180_000,
                monthly_unearned_income_cents=0,
                tax_filer_status="filer",
            ),
            PersonFact(
                person_id="c1",
                age=6,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
                months_in_home=12,
                tax_filer_status="non_filer",
                claimed_as_dependent_by="p1",
            ),
        ]

    def test_notice_templates_spanish_diacritics_draft_voice_and_schema_version(self) -> None:
        ctx = {
            "program_name": "Food Help (SNAP)",
            "program_name_es": "Ayuda de Alimentos",
            "as_of_iso": "2026-12-07",
            "monthly_benefit": "$546.00",
            "annual_benefit": "$3,200.00",
            "cure_days": 10,
            "appeal_days": 90,
            "missing_fields": "income",
            "gross_income": "$4,900.00",
            "gross_limit": "$4,442.00",
            "net_income": "$3,100.00",
            "net_limit": "$2,800.00",
        }
        annual_es = render_template_placeholders(_TEMPLATES_ES["approval_annual"], ctx)
        self.assertIn("por el a\u00f1o", annual_es)
        self.assertNotIn("por el ano", annual_es)

        head_es = render_template_placeholders(_TEMPLATES_ES["approval_headline"], ctx)
        self.assertNotIn("aprobado", head_es)
        self.assertIn("Borrador:", head_es)

        hearing_es = render_template_placeholders(_TEMPLATES_ES["hearing_rights_benefit"], ctx)
        self.assertIn("antes de la fecha de cambio", hearing_es)
        self.assertNotIn("a tiempo", hearing_es)

        snap_bi = generate_statutory_notice(
            self.repo,
            "SNAP",
            self._sample_household(),
            DwellingAndCaseFacts(
                jurisdiction="phl",
                as_of_date=date(2026, 12, 7),
                monthly_rent_or_mortgage_cents=110_000,
                has_heating_cooling_or_liheap_gt_20=True,
            ),
            language="bilingual",
        )
        self.assertEqual(snap_bi.lint_report.schema_version, "4.0.0")
        self.assertIn("Draft check:", snap_bi.action_headline)
        self.assertIn("not an agency notice", snap_bi.fair_hearing_and_appeal_rights)
        self.assertIn("7 CFR sec. 272.4(b)", snap_bi.statutory_citations)
        self.assertNotIn("42 CFR sec. 435.905(b)", snap_bi.statutory_citations)

    def test_eitc_notice_excludes_snap_medicaid_citations_and_90_day_hearing(self) -> None:
        eitc_notice = generate_statutory_notice(
            self.repo,
            "EITC",
            self._sample_household(),
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=date(2026, 12, 7),
            ),
            language="bilingual",
        )
        self.assertNotIn("7 CFR sec. 273.10(g)", eitc_notice.statutory_citations)
        self.assertNotIn("7 CFR sec. 272.4(b)", eitc_notice.statutory_citations)
        self.assertNotIn("42 CFR sec. 431.210", eitc_notice.statutory_citations)
        self.assertNotIn("42 CFR sec. 435.905(b)", eitc_notice.statutory_citations)
        self.assertNotIn("90 days", eitc_notice.fair_hearing_and_appeal_rights)
        self.assertIn("tax agency notice", eitc_notice.fair_hearing_and_appeal_rights)
        assert eitc_notice.spanish_action_headline is not None
        self.assertIn("Cr\u00e9dito", eitc_notice.spanish_action_headline)

    def test_notice_generator_handles_unverified_authority_non_vita_scope_and_non_income_denial(
        self,
    ) -> None:
        from unittest.mock import patch

        members = self._sample_household()
        case = DwellingAndCaseFacts(jurisdiction="tx", as_of_date=date(2026, 12, 7))

        fake_unverified = ProgramDetermination(
            program="LIHEAP",
            status="NO_VERIFIED_AUTHORITY",
            reason="No verified rule window.",
        )
        with patch(
            "policy_system.work_a_case.notices.generator.MultiProgramEvaluator.evaluate_all"
        ) as mock_eval:
            mock_eval.return_value.results = [fake_unverified]
            unv_notice = generate_statutory_notice(
                self.repo, "LIHEAP", members, case, language="bilingual"
            )
            self.assertEqual(unv_notice.notice_type, "NO_VERIFIED_AUTHORITY")
            self.assertIn("not a denial", " ".join(unv_notice.plain_reason_paragraphs))
            self.assertNotIn("90 days", unv_notice.fair_hearing_and_appeal_rights)

            fake_scope = ProgramDetermination(
                program="Medicaid",
                status="OUT_OF_SCOPE",
                reason="Outside modeled rules.",
            )
            mock_eval.return_value.results = [fake_scope]
            scope_notice = generate_statutory_notice(
                self.repo, "Medicaid", members, case, language="bilingual"
            )
            self.assertEqual(scope_notice.notice_type, "OUT_OF_SCOPE")
            self.assertNotIn("free site limits", " ".join(scope_notice.plain_reason_paragraphs))

            fake_non_income_denial = ProgramDetermination(
                program="SNAP",
                status="INELIGIBLE",
                reason="Asset or non-income rule not met.",
            )
            mock_eval.return_value.results = [fake_non_income_denial]
            with patch("policy_system.work_a_case.notices.generator.prove_program_denial", return_value=None):
                den_notice = generate_statutory_notice(
                    self.repo, "SNAP", members, case, language="bilingual"
                )
            self.assertEqual(den_notice.notice_type, "DENIAL")
            body = " ".join(den_notice.plain_reason_paragraphs)
            self.assertNotIn("income is over the limit", body)
            self.assertIn("program rule is not met", body)

            fake_tanf_monthly = ProgramDetermination(
                program="TANF",
                status="ELIGIBLE",
                monthly_amount_cents=40_000,
                annual_amount_cents=480_000,
                reason="Eligible monthly cash grant.",
            )
            mock_eval.return_value.results = [fake_tanf_monthly]
            tanf_notice = generate_statutory_notice(
                self.repo, "TANF", members, case, language="bilingual"
            )
            self.assertIn("$400.00 a month", " ".join(tanf_notice.plain_reason_paragraphs))

    def test_pr_non_snap_exclusion_does_not_suggest_pan(self) -> None:
        rep = lint_notice_text(
            ["Medicaid community engagement work rules apply to you."],
            language="en",
            jurisdiction="pr",
        )
        self.assertFalse(rep.passed)
        pr_med_issues = [
            i for i in rep.issues if "med-community-engagement" in i.rule_id
        ]
        self.assertTrue(pr_med_issues)
        for issue in pr_med_issues:
            self.assertNotIn("PAN", issue.message)
            self.assertNotIn("2028", issue.message)

    def test_tax_consent_rejected_request_writes_no_audit_event_and_summary_names_recipient(
        self,
    ) -> None:
        local_repo = SeedSqlMemoryRepository()
        local_svc = PolicyService(local_repo)
        before_count = len(local_repo.audit_log)
        with self.assertRaises(ValueError):
            local_svc.issue_tax_consent(
                IRC7216ConsentRequest(
                    taxpayer_name="Jordan Rivera",
                    consent_to_use=True,
                    consent_to_disclose=True,
                    taxpayer_electronic_signature="Jordan Rivera",
                    standalone_after_8879_confirmed=True,
                )
            )
        self.assertEqual(len(local_repo.audit_log), before_count)

        self.assertTrue(
            any(
                "may not protect your tax return information from further use or distribution"
                in n
                for n in REV_PROC_2013_14_MANDATORY_NOTICES
            )
        )

        receipt = local_svc.issue_tax_consent(
            IRC7216ConsentRequest(
                taxpayer_name="Jordan Rivera",
                preparer_or_site_name="Community Tax Site",
                recipient_name="County Benefits Desk",
                purpose="Screen for food and health help.",
                consent_to_use=False,
                consent_to_disclose=True,
                taxpayer_electronic_signature="Jordan Rivera",
                standalone_after_8879_confirmed=True,
            )
        )
        self.assertIn("Community Tax Site", receipt.plain_language_summary)
        self.assertIn("County Benefits Desk", receipt.plain_language_summary)
        self.assertIn("Screen for food and health help.", receipt.plain_language_summary)

    def test_cure_notice_spanish_parity_needs_review_and_citation_scoping(self) -> None:
        needs_review_proof = DocumentSufficiencyProof(
            overall_verdict="NEEDS_REVIEW",
            solver_backend="python_fallback",
            minimality_verified=True,
            cure_window_days=10,
            cure_citation="42 CFR sec. 435.952",
            per_program_verdicts={
                "Medicaid": ProgramProofVerdict(
                    program="Medicaid",
                    status="NEEDS_REVIEW",
                    citation="42 CFR sec. 435.952",
                    explanation="Pending worker review.",
                )
            },
        )
        nr_notice = _build_cure_notice("pa", date(2026, 12, 7), "paystub", needs_review_proof)
        assert nr_notice is not None
        self.assertIn("do not need to send a new file right now", " ".join(nr_notice.resident_paragraphs))
        self.assertIn("revisi\u00f3n", " ".join(nr_notice.spanish_paragraphs))
        self.assertNotIn("7 CFR sec. 273.2(c)(5)", nr_notice.statutory_citations)
        self.assertNotIn("7 CFR sec. 272.4(b)", nr_notice.statutory_citations)
        self.assertIn("42 CFR sec. 435.905(b)", nr_notice.statutory_citations)

        vita_id_proof = DocumentSufficiencyProof(
            overall_verdict="UNSAT",
            solver_backend="python_fallback",
            minimality_verified=True,
            cure_window_days=10,
            cure_citation="IRS Pub. 4012",
            unsat_core=["vita_photo_id_unexpired"],
            per_program_verdicts={
                "VITA": ProgramProofVerdict(
                    program="VITA",
                    status="UNSAT",
                    citation="IRS Pub. 4012",
                    explanation="Expired ID.",
                )
            },
        )
        vita_notice = _build_cure_notice("tx", date(2026, 12, 7), "photo_id", vita_id_proof)
        assert vita_notice is not None
        self.assertNotIn("Your ID works for food help", " ".join(vita_notice.resident_paragraphs))
        self.assertNotIn("7 CFR sec. 273.2(c)(5)", vita_notice.statutory_citations)

        recency_proof = DocumentSufficiencyProof(
            overall_verdict="UNSAT",
            solver_backend="python_fallback",
            minimality_verified=True,
            cure_window_days=10,
            cure_citation="7 CFR sec. 273.2(f)",
            abductive_recourse=[
                AbductiveRecourseAction(
                    variable_name="document_age_days",
                    current_value=45,
                    target_value=30,
                    signed_delta=-15,
                    unit="days",
                    violated_rule_id="DOC_PAY_RECENCY",
                    citation="7 CFR sec. 273.2(f)",
                    surgical_rfi_instruction="Send a newer pay stub.",
                )
            ],
            per_program_verdicts={
                "SNAP": ProgramProofVerdict(
                    program="SNAP",
                    status="UNSAT",
                    citation="7 CFR sec. 273.2(f)",
                    explanation="Pay stub is too old.",
                )
            },
        )
        rec_notice = _build_cure_notice("pa", date(2026, 12, 7), "paystub", recency_proof)
        assert rec_notice is not None
        es_joined = " ".join(rec_notice.spanish_paragraphs)
        self.assertIn("45 d\u00edas", es_joined)
        self.assertIn("30 d\u00edas", es_joined)
        self.assertIn("tal\u00f3n", es_joined)

    def test_oracle_unknown_jur_and_known_denial_have_honest_caper_and_no_pa_phone(self) -> None:
        km = OracleSigningKeyManager()
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=490_000,
                monthly_unearned_income_cents=0,
                tax_filer_status="filer",
            ),
            PersonFact(
                person_id="c1",
                age=6,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
                months_in_home=12,
                tax_filer_status="non_filer",
                claimed_as_dependent_by="p1",
            ),
        ]
        unk = prove_and_notice_bundle(
            OracleProveRequest(
                agency_id="demo_agency",
                jurisdiction_code="zz",
                as_of_date=date(2026, 12, 7),
                household_members=members,
                case_facts=DwellingAndCaseFacts(jurisdiction="zz", as_of_date=date(2026, 12, 7)),
                requested_programs=["SNAP"],
            ),
            repo=self.repo,
            key_manager=km,
        )
        self.assertFalse(unk.statutory_notice.goldberg_v_kelly_compliant)
        self.assertEqual(unk.statutory_notice.caper_elements_verified, 0)
        self.assertNotIn("90 days", unk.statutory_notice.appeal_rights_block)
        self.assertNotIn("7 CFR 273.15", unk.statutory_notice.appeal_rights_block)

        known = prove_and_notice_bundle(
            OracleProveRequest(
                agency_id="pa_dhs",
                jurisdiction_code="phl",
                as_of_date=date(2026, 12, 7),
                household_members=members,
                case_facts=DwellingAndCaseFacts(
                    jurisdiction="phl",
                    as_of_date=date(2026, 12, 7),
                    monthly_rent_or_mortgage_cents=120_000,
                    has_heating_cooling_or_liheap_gt_20=True,
                    is_phl_resident=True,
                ),
                requested_programs=["SNAP"],
                caller_context=OracleCallerContext(locale="es"),
            ),
            repo=self.repo,
            key_manager=km,
        )
        self.assertNotIn("1-800-692-7462", known.statutory_notice.plain_language_summary)
        self.assertNotIn("1-800-692-7462", known.statutory_notice.appeal_rights_block)
        self.assertEqual(known.statutory_notice.caper_elements_verified, 7)
        self.assertTrue(known.statutory_notice.goldberg_v_kelly_compliant)

    def test_documents_vita_7216_gate_tx_citations_phl_wording_and_templates(self) -> None:
        members = self._sample_household()
        tx_case = DwellingAndCaseFacts(
            jurisdiction="tx",
            as_of_date=date(2026, 11, 29),
            irc_7216_consent_signed=False,
        )
        chk_tx = build_required_documents_checklist(self.repo, members, tx_case)
        for item in chk_tx.items:
            self.assertNotIn("PA DHS", item.citation)
            self.assertNotIn("PA SNAP", item.citation)
        child_card = next(i for i in chk_tx.items if i.template_id == "tpl_child_ssn_and_birth")
        self.assertIn("26 U.S.C. sec. 24(h)(7)", child_card.citation)
        self.assertNotIn("26 U.S.C. sec. 24(e)", child_card.citation)

        chk_phl = build_required_documents_checklist(
            self.repo,
            members,
            DwellingAndCaseFacts(jurisdiction="phl", as_of_date=date(2026, 11, 29)),
        )
        phl_card = next(i for i in chk_phl.items if i.template_id == "tpl_phl_w2_and_property")
        self.assertIn("1.5% reduced tax rate", phl_card.why_needed)
        self.assertNotIn("1.5% refund rate", phl_card.why_needed)

        tx_w2 = PreClassifiedDocument(
            jurisdiction="tx",
            as_of_date=date(2026, 11, 29),
            document_type="W-2",
            tin_or_last4="900-12-4821",
            w2_box1_wages_cents=1_800_000,
            human_confirmed=True,
        )
        mapped = map_confirmed_documents_to_case(self.repo, members, tx_case, [tx_w2])
        self.assertTrue(mapped.fti_blocked_from_benefits)
        self.assertNotIn("PA Schedule SP", mapped.fti_gate_explanation)
        self.assertNotIn("Philadelphia Wage Tax", mapped.fti_gate_explanation)
        vita_det = next(r for r in mapped.evaluation.results if r.program == "VITA")
        self.assertEqual(vita_det.status, "CONSENT_REQUIRED")

        doc_html = self.client.get("/documents?jurisdiction=phl&as_of=2026-11-29").text
        self.assertIn("including public manual check submissions on this form", doc_html)
        self.assertIn("no OCR is performed on this page", doc_html)

        staff_html = (TEMPLATES_DIR / "staff_task_workspace.html").read_text(encoding="utf-8")
        self.assertIn("Workspace intake", staff_html)
        self.assertIn("Run household rules for this document", staff_html)
        self.assertIn("Reading the document on this service's server", staff_html)
        self.assertNotIn("Transient intake", staff_html)
        self.assertNotIn("Run household rules without saving", staff_html)
        self.assertNotIn("Reading the document locally", staff_html)


if __name__ == "__main__":
    unittest.main()
