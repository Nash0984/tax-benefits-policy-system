from __future__ import annotations

import ast
import io
import os
import re
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from mcp_test_client import call_mcp_tool
from PIL import Image, ImageDraw
from pypdf import PdfWriter

from policy_system.check_documents.documents import (
    PreClassifiedDocument,
    build_required_documents_checklist,
    inspect_upload_bytes_zero_ocr,
    map_confirmed_documents_to_case,
    mask_tin_to_last4,
)
from policy_system.connect_software.http_api import (
    PolicyService,
    create_app_and_mcp,
)
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.verification.prover_sufficiency import (
    prove_document_sufficiency,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository


def _make_valid_pdf_bytes() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_sharp_document_png() -> bytes:
    img = Image.new("L", (640, 480), color=245)
    draw = ImageDraw.Draw(img)
    for y in range(40, 440, 24):
        draw.rectangle([40, y, 580, y + 8], fill=20)
    for x in range(40, 600, 40):
        draw.line([(x, 30), (x, 450)], fill=35, width=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_blank_low_contrast_png() -> bytes:
    img = Image.new("L", (640, 480), color=200)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


POLICY_SOURCE_TEXT_READERS = {"src/policy_system/read_and_change_rules/policy_sources/source_evidence.py"}


class TestUnifiedDocumentIntelligence(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SeedSqlMemoryRepository()
        self.svc = PolicyService(self.repo)

    # Suite 17: SNAP 7 CFR sec. 273.2(f)(1)(vii) vs VITA IRS Pub. 4012 Expired Photo ID Divergence
    def test_17_snap_vs_vita_expired_photo_id_divergence(self) -> None:
        proof = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="phl",
            as_of_date=date(2026, 11, 29),
            proof_type="identity_verification",
            document_type="drivers_license",
            target_programs=["SNAP", "Medicaid", "VITA"],
            confidence_bps=9800,
            human_confirmed=True,
            document_effective_date=date(2021, 5, 1),
            expiration_date=date(2025, 5, 1),
        )
        self.assertEqual(proof.per_program_verdicts["SNAP"].status, "SAT")
        self.assertIn("273.2(f)(1)(vii)", proof.per_program_verdicts["SNAP"].citation)
        self.assertEqual(proof.per_program_verdicts["Medicaid"].status, "SAT")
        self.assertEqual(proof.per_program_verdicts["VITA"].status, "UNSAT")
        self.assertIn("vita_photo_id_unexpired", proof.unsat_core)
        self.assertEqual(proof.overall_verdict, "UNSAT")

        # SNAP-only submission with the exact same expired license returns overall SAT!
        snap_only = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            proof_type="identity_verification",
            document_type="drivers_license",
            target_programs=["SNAP"],
            confidence_bps=9800,
            human_confirmed=True,
            expiration_date=date(2024, 1, 15),
        )
        self.assertEqual(snap_only.overall_verdict, "SAT")

    # Suite 18: Effective-Date Staleness Parameters (30d PA/US vs 60d TX A-1370 & $150 TWN)
    def test_18_texas_60_day_recency_and_150_twn_consistency(self) -> None:
        # 45-day-old paystub on 2026-11-29 (period ended 2026-10-15): UNSAT in PA (30d), SAT in TX (60d)!
        pa_45d = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            proof_type="income_verification",
            document_type="paystub",
            target_programs=["SNAP"],
            document_effective_date=date(2026, 10, 15),
        )
        self.assertEqual(pa_45d.document_age_days, 45)
        self.assertEqual(pa_45d.overall_verdict, "UNSAT")
        self.assertIn("income_doc_recency_within_limit", pa_45d.unsat_core)

        tx_45d = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="tx",
            as_of_date=date(2026, 11, 29),
            proof_type="income_verification",
            document_type="paystub",
            target_programs=["SNAP"],
            document_effective_date=date(2026, 10, 15),
            reported_monthly_income_cents=215_000,
            electronic_wage_match_cents=227_000,  # $120 variance <= $150 TWN limit
        )
        self.assertEqual(tx_45d.overall_verdict, "SAT")

        # $180 TWN variance (> $150 A-1370 limit) triggers tx_twn_monthly_variance_consistent UNSAT
        tx_twn_fail = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="tx",
            as_of_date=date(2026, 11, 29),
            proof_type="income_verification",
            document_type="paystub",
            target_programs=["SNAP"],
            document_effective_date=date(2026, 10, 15),
            reported_monthly_income_cents=215_000,
            electronic_wage_match_cents=233_000,  # $180 variance > $150
        )
        self.assertEqual(tx_twn_fail.overall_verdict, "UNSAT")
        self.assertIn("tx_twn_monthly_variance_consistent", tx_twn_fail.unsat_core)

        # 74-day-old paystub in TX (> 60d A-1370 limit) returns UNSAT
        tx_74d = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="tx",
            as_of_date=date(2026, 11, 29),
            proof_type="income_verification",
            document_type="paystub",
            target_programs=["SNAP"],
            document_effective_date=date(2026, 9, 16),
        )
        self.assertEqual(tx_74d.document_age_days, 74)
        self.assertEqual(tx_74d.overall_verdict, "UNSAT")

    # Suite 19: PA 10-Day Initial vs 30-Day Renewal Cure Windows & PR 2010-07-01 Birth Certificate
    def test_19_pa_cure_windows_and_puerto_rico_birth_certificate_cutoff(self) -> None:
        pa_init = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            proof_type="citizenship_or_birth_record",
            document_type="pr_birth_certificate",
            target_programs=["SNAP"],
            application_stage="initial",
            document_effective_date=date(2008, 5, 14),
        )
        self.assertEqual(pa_init.overall_verdict, "UNSAT")
        self.assertEqual(pa_init.cure_window_days, 10)
        self.assertIn("pr_birth_cert_issue_date_post_cutoff", pa_init.unsat_core)

        pa_renew = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            proof_type="citizenship_or_birth_record",
            document_type="pr_birth_certificate",
            target_programs=["SNAP"],
            application_stage="renewal",
            document_effective_date=date(2010, 6, 30),  # 1 day before July 1, 2010!
        )
        self.assertEqual(pa_renew.overall_verdict, "UNSAT")
        self.assertEqual(pa_renew.cure_window_days, 30)

        # Exact boundary date 2010-07-01 in standalone territory 'pr' -> SAT!
        pr_valid = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="pr",
            as_of_date=date(2026, 11, 29),
            proof_type="citizenship_or_birth_record",
            document_type="pr_birth_certificate",
            target_programs=["Cross Program"],
            document_effective_date=date(2010, 7, 1),
        )
        self.assertEqual(pr_valid.overall_verdict, "SAT")

    # Suite 20: 7 CFR sec. 273.2(f)(3)(ii) Deductible Non-Denial, PA Questionable Shelter, & P.L. 119-21 Internet Strip
    def test_20_deductible_expense_non_denial_and_internet_strip_in_unified_evaluator(self) -> None:
        # 1. In PA, non-questionable shelter proof is WAIVED_NOT_QUESTIONABLE (sec. 578.32)
        pa_waived = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            proof_type="shelter_expense",
            document_type="lease_or_rent_receipt",
            target_programs=["SNAP"],
            shelter_is_questionable=False,
        )
        self.assertEqual(pa_waived.per_program_verdicts["SNAP"].status, "WAIVED_NOT_QUESTIONABLE")
        self.assertEqual(pa_waived.overall_verdict, "SAT")

        # 2. When shelter IS questionable and the uploaded bill is stale + has $65 internet fee,
        #    SNAP is NOT denied: 7 CFR sec. 273.2(f)(3)(ii) disallows only the unverified deduction!
        members = [
            PersonFact(
                person_id="p1",
                age=35,
                is_primary_applicant=True,
                monthly_wages_cents=150_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=6,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            monthly_rent_or_mortgage_cents=96_500,  # includes $300 unverified increase + $65 internet
            has_heating_cooling_or_liheap_gt_20=True,
            shelter_is_questionable=True,
        )
        stale_bill = PreClassifiedDocument(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            document_type="lease_or_rent_receipt",
            proof_type="shelter_expense",
            target_programs=["SNAP"],
            document_effective_date=date(2026, 7, 1),  # 151 days old (> 60d)
            expense_amount_cents=30_000,
            internet_fee_cents=6_500,
            shelter_is_questionable=True,
            human_confirmed=True,
        )
        mapped = map_confirmed_documents_to_case(self.repo, members, case, [stale_bill])
        snap_det = next(r for r in mapped.evaluation.results if r.program == "SNAP")
        self.assertEqual(snap_det.status, "ELIGIBLE")
        self.assertGreater(snap_det.monthly_amount_cents, 0)
        self.assertIn("7 CFR sec. 273.2(f)(3)(ii)", snap_det.citations)
        self.assertIn("P.L. 119-21 sec. 10104 (7 U.S.C. sec. 2014(e)(6))", snap_det.citations)
        ws_steps = {w.step: w.amount_cents for w in snap_det.worksheet}
        self.assertEqual(ws_steps["unverified_deduction_disallowed_non_denial"], 30_000)
        self.assertEqual(ws_steps["excluded_internet_fee"], 6_500)

    # Suite 21: Medicaid 42 CFR sec. 435.952 Electronic-First Waiver, Expedited SNAP, & ABAWD 80h
    def test_21_medicaid_electronic_compatibility_expedited_snap_and_abawd_hours(self) -> None:
        med_waived = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="pa",
            as_of_date=date(2026, 11, 29),
            proof_type="income_verification",
            document_type="paystub",
            target_programs=["Medicaid"],
            reported_monthly_income_cents=140_000,
            electronic_wage_match_cents=155_000,
        )
        self.assertEqual(med_waived.per_program_verdicts["Medicaid"].status, "WAIVED_ELECTRONIC")
        self.assertIn("435.952", med_waived.per_program_verdicts["Medicaid"].citation)

        # Also verify MultiProgramEvaluator._eval_medicaid directly emits 42 CFR sec. 435.952(b)-(c)(1)
        ev = MultiProgramEvaluator(self.repo).evaluate_all(
            [
                PersonFact(
                    person_id="p1",
                    age=29,
                    is_primary_applicant=True,
                    monthly_wages_cents=140_000,
                    monthly_unearned_income_cents=0,
                )
            ],
            DwellingAndCaseFacts(
                jurisdiction="pa",
                as_of_date=date(2026, 11, 29),
                electronic_wage_match_monthly_cents=155_000,
            ),
        )
        med_det = next(r for r in ev.results if r.program == "Medicaid")
        self.assertEqual(med_det.status, "ELIGIBLE")
        self.assertIn("42 CFR sec. 435.952(b)-(c)(1)", med_det.citations)

        # Expedited 7-day SNAP postpones income proof (only identity is mandatory)
        exp_inc = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="ny",
            as_of_date=date(2026, 11, 29),
            proof_type="income_verification",
            document_type="paystub",
            target_programs=["SNAP"],
            application_stage="expedited",
        )
        self.assertEqual(exp_inc.per_program_verdicts["SNAP"].status, "WAIVED_NOT_QUESTIONABLE")

        # Recertification income change <= $50 ($40 delta) waived under 7 CFR sec. 273.2(f)(8)(i)(A)
        recert_waived = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="us",
            as_of_date=date(2026, 11, 29),
            proof_type="income_verification",
            document_type="paystub",
            target_programs=["SNAP"],
            application_stage="renewal",
            prior_verified_amount_cents=120_000,
            reported_monthly_income_cents=124_000,
            income_source_changed=False,
        )
        self.assertEqual(recert_waived.per_program_verdicts["SNAP"].status, "WAIVED_NOT_QUESTIONABLE")

        # ABAWD 64h (< 80h) UNSAT vs 82h (>= 80h) SAT
        ab_short = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="nm",
            as_of_date=date(2026, 11, 29),
            proof_type="abawd_work_requirement",
            document_type="abawd_work_hours_log",
            target_programs=["SNAP"],
            verified_monthly_hours=64,
        )
        self.assertEqual(ab_short.overall_verdict, "UNSAT")
        ab_ok = prove_document_sufficiency(
            repo=self.repo,
            jurisdiction="nm",
            as_of_date=date(2026, 11, 29),
            proof_type="abawd_work_requirement",
            document_type="abawd_work_hours_log",
            target_programs=["SNAP"],
            verified_monthly_hours=82,
        )
        self.assertEqual(ab_ok.overall_verdict, "SAT")

    # Suite 22: FTI Segregation (DOC-03), Confirmation Gate (DOC-02), & W-2 Phila. Wage Tax Refund
    @patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"})
    def test_22_fti_segregation_confirmation_gate_and_phl_w2_wage_tax_refund(self) -> None:
        last4, masked = mask_tin_to_last4("900-12-4821")
        self.assertEqual(last4, "4821")
        self.assertEqual(masked, "XXX-XX-4821")

        # Base household has None wages until documents are confirmed & mapped
        members = [
            PersonFact(
                person_id="p1",
                age=34,
                is_primary_applicant=True,
                monthly_wages_cents=None,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=8,
                parent_ids=["p1"],
                claimed_as_dependent_by="p1",
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        case_no_consent = DwellingAndCaseFacts(
            jurisdiction="phl",
            as_of_date=date(2026, 11, 29),
            monthly_rent_or_mortgage_cents=95_000,
            has_heating_cooling_or_liheap_gt_20=True,
            irc_7216_consent_signed=False,
        )

        # 1. DOC-02: Unconfirmed W-2 is skipped and never mutates tax or benefit facts
        unconfirmed_w2 = PreClassifiedDocument(
            jurisdiction="phl",
            as_of_date=date(2026, 11, 29),
            document_type="W-2",
            tin_or_last4="900-12-4821",
            w2_box1_wages_cents=1_800_000,  # $18,000/yr -> 100% PA SP for 1 adult + 1 dep ($15,500? wait: 18000 is 80% decile!)
            w2_box18_local_wages_cents=1_800_000,
            w2_box19_local_tax_cents=67_230,  # 3.735% of $18,000 = $672.30
            w2_box20_locality="PHL",
            human_confirmed=False,
        )
        res_unconf = map_confirmed_documents_to_case(
            self.repo, members, case_no_consent, [unconfirmed_w2]
        )
        self.assertEqual(res_unconf.skipped_unconfirmed_ids, ["W-2#1"])
        phl_unconf = next(
            r for r in res_unconf.evaluation.results if r.program == "Philadelphia Wage Tax Refund"
        )
        self.assertEqual(phl_unconf.status, "MISSING_FACTS")

        # 2. DOC-03: Confirmed W-2 WITHOUT IRC 7216 consent populates PA Schedule SP + Phila. Wage
        #    Tax Refund ($672.30 withheld - $270.00 at 1.50% = $402.30 = 40230c), while SNAP stays
        #    MISSING_FACTS because FTI cannot cross into non-tax benefits without IRC 7216 consent!
        confirmed_w2 = PreClassifiedDocument(
            **{**jsonable_encoder(unconfirmed_w2), "human_confirmed": True}
        )
        with patch.dict("os.environ", {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
            eval_doc = self.svc.evaluate_document(confirmed_w2)
        self.assertTrue(eval_doc.is_fti_record)
        self.assertEqual(len(self.svc.documents.fti_extractions), 1)
        self.assertEqual(len(self.svc.documents.submissions), 0)
        assert eval_doc.fti_extraction is not None
        self.assertEqual(eval_doc.fti_extraction.masked_tin_last4, "4821")

        # Verify audit_events ledger segregated W-2 fields into fti_payload and kept hash chain valid
        op_events = self.repo.list_operational_audit_events()
        fti_events = self.repo.list_fti_audit_events()
        self.assertEqual(len(fti_events), 1)
        self.assertNotIn("w2_box1_wages_cents", op_events[0]["operational_payload"])
        self.assertEqual(fti_events[0]["fti_payload"]["w2_box19_local_tax_cents"], 67_230)
        self.assertTrue(self.repo.verify_audit_chain().valid)

        res_no_7216 = map_confirmed_documents_to_case(
            self.repo, members, case_no_consent, [confirmed_w2]
        )
        self.assertTrue(res_no_7216.fti_blocked_from_benefits)
        phl_tax = next(
            r for r in res_no_7216.evaluation.results if r.program == "Philadelphia Wage Tax Refund"
        )
        pa_sp = next(
            r for r in res_no_7216.evaluation.results if r.program == "PA Schedule SP Tax Forgiveness"
        )
        snap_no_7216 = next(r for r in res_no_7216.evaluation.results if r.program == "SNAP")
        self.assertEqual(pa_sp.status, "ELIGIBLE")
        self.assertEqual(phl_tax.status, "ELIGIBLE")
        self.assertEqual(phl_tax.annual_amount_cents, 40_230)
        self.assertEqual(snap_no_7216.status, "MISSING_FACTS")

        # 3. With IRC sec. 7216 consent signed, SNAP, Medicaid, CHIP, and LIHEAP also evaluate!
        case_with_consent = DwellingAndCaseFacts(
            **{**jsonable_encoder(case_no_consent), "irc_7216_consent_signed": True}
        )
        res_with_7216 = map_confirmed_documents_to_case(
            self.repo, members, case_with_consent, [confirmed_w2]
        )
        self.assertFalse(res_with_7216.fti_blocked_from_benefits)
        snap_with_7216 = next(r for r in res_with_7216.evaluation.results if r.program == "SNAP")
        self.assertEqual(snap_with_7216.status, "ELIGIBLE")
        self.assertGreater(snap_with_7216.monthly_amount_cents, 0)

    # Suite 23: Zero-OCR Quality Gate, Multipart Upload, 10 Workspaces, Review Queue & 11 MCP Tools
    def test_23_zero_ocr_quality_multipart_upload_workspaces_and_mcp_tools(self) -> None:
        pdf_ok = inspect_upload_bytes_zero_ocr(_make_valid_pdf_bytes(), "application/pdf")
        self.assertTrue(pdf_ok.passed)
        self.assertEqual(pdf_ok.page_count, 1)

        pdf_bad = inspect_upload_bytes_zero_ocr(b"not-a-pdf", "application/pdf")
        self.assertFalse(pdf_bad.passed)

        img_ok = inspect_upload_bytes_zero_ocr(_make_sharp_document_png(), "image/png")
        self.assertTrue(img_ok.passed)
        assert img_ok.sharpness_score is not None
        self.assertGreaterEqual(img_ok.sharpness_score, 2.0)

        img_blur = inspect_upload_bytes_zero_ocr(_make_blank_low_contrast_png(), "image/png")
        self.assertFalse(img_blur.passed)

        app, mcp_srv = create_app_and_mcp(lambda: self.svc)
        client = TestClient(app)

        # Verify /documents and /review-queue server-rendered HTML workspaces
        doc_page = client.get("/documents", params={"jurisdiction": "phl", "as_of": "2026-11-29"})
        self.assertEqual(doc_page.status_code, 200)
        self.assertNotIn('capture="environment"', doc_page.text)
        self.assertIn("Staff sign-in to upload", doc_page.text)
        self.assertNotIn("View Review Queue", doc_page.text)
        self.assertIn("No outside AI is used.", doc_page.text)
        self.assertNotIn("Outside AI model in use.", doc_page.text)
        self.assertIn("Plain-language glossary check passed", doc_page.text)

        ui_svc = PolicyService(SeedSqlMemoryRepository())
        ui_app, _ = create_app_and_mcp(lambda: ui_svc)
        ui_client = TestClient(ui_app)
        unauthorized_form_upload = ui_client.post(
            "/documents?jurisdiction=phl&as_of=2026-11-29",
            data={"scenario": "phl_w2_wage_tax_refund", "document_type": "paystub"},
            files={"upload_file": ("paystub.png", _make_sharp_document_png(), "image/png")},
        )
        self.assertEqual(unauthorized_form_upload.status_code, 401)
        from policy_system.work_a_case.staff_access import (
            DocumentUploaderPrincipal,
            optional_document_uploader,
            require_document_uploader,
        )

        uploader = DocumentUploaderPrincipal(
            subject="resident-test",
            actor_type="resident",
            organization_id="pa_dhs",
        )
        ui_app.dependency_overrides[optional_document_uploader] = lambda: uploader
        with patch.object(
            ui_svc.documents._extractor,
            "extract_candidate",
            side_effect=AssertionError("The browser form must not send files to an outside model."),
        ) as external_extractor:
            form_upload = ui_client.post(
                "/documents?jurisdiction=phl&as_of=2026-11-29",
                data={"scenario": "phl_w2_wage_tax_refund", "document_type": "paystub"},
                files={"upload_file": ("paystub.png", _make_sharp_document_png(), "image/png")},
            )
        self.assertEqual(form_upload.status_code, 200)
        external_extractor.assert_not_called()
        self.assertIn("No outside AI is used.", form_upload.text)
        self.assertIn('capture="environment"', ui_client.get("/documents").text)
        self.assertNotIn("View Review Queue", ui_client.get("/documents").text)

        # Multipart upload with DOC-011 (< 70% confidence -> NEEDS_REVIEW)
        app.dependency_overrides[require_document_uploader] = lambda: uploader
        up_res = client.post(
            "/api/v1/documents/upload",
            data={
                "jurisdiction": "pa",
                "as_of_date": "2026-11-29",
                "document_type": "paystub",
                "confidence_bps": "6200",
                "human_confirmed": "false",
                "document_effective_date": "2026-11-15",
                "gross_pay_cents": "100000",
                "pay_frequency": "biweekly",
            },
            files={"file": ("paystub.pdf", _make_valid_pdf_bytes(), "application/pdf")},
        )
        self.assertEqual(up_res.status_code, 200)
        up_json = up_res.json()
        self.assertEqual(up_json["sufficiency"]["overall_verdict"], "NEEDS_REVIEW")
        self.assertEqual(up_json["sufficiency"]["gate_code"], "DOC-011")
        rec_id = up_json["record_id"]
        uploaded_record = next(
            entry for entry in self.svc.documents.submissions
            if entry.submission_id == rec_id
        )
        self.assertEqual(uploaded_record.owner_sub, "resident-test")
        self.assertEqual(uploaded_record.agency_id, "pa_dhs")
        self.assertTrue(uploaded_record.case_id.startswith("unlinked-case-"))
        self.assertTrue(uploaded_record.person_id.startswith("unlinked-person-"))

        # Worker approves in /review-queue POST -> transitions to SAT and updates telemetry!
        from policy_system.work_a_case.staff_access import (
            StaffPrincipal,
            require_document_review_staff,
        )

        self.assertEqual(client.get("/review-queue").status_code, 503)
        reviewer = StaffPrincipal(
            subject="caseworker-test",
            role="caseworker",
            organization_id="pa_dhs",
            aal_level="AAL2",
        )
        app.dependency_overrides[require_document_review_staff] = lambda: reviewer
        rq_get = client.get("/review-queue", params={"verdict": "NEEDS_REVIEW"})
        self.assertEqual(rq_get.status_code, 200)
        self.assertIn(rec_id, rq_get.text)

        rq_post = client.post(
            "/review-queue?jurisdiction=pa&as_of=2026-11-29&verdict=SAT",
            data={"record_id": rec_id, "action": "approve"},
        )
        self.assertEqual(rq_post.status_code, 200)
        self.assertIn("100.0%", rq_post.text)
        telemetry_before_foreign_record = client.get("/api/v1/documents/telemetry")
        self.assertEqual(telemetry_before_foreign_record.status_code, 200)

        foreign_record = uploaded_record.model_copy(
            update={
                "submission_id": "cross-agency-review-record",
                "agency_id": "tx_hhsc",
            }
        )
        self.repo.upsert_document_submission(
            submission_id=foreign_record.submission_id,
            agency_id=foreign_record.agency_id,
            owner_sub=foreign_record.owner_sub,
            jurisdiction_code=foreign_record.jurisdiction_code,
            record_payload=jsonable_encoder(foreign_record),
        )
        scoped_queue = client.get("/review-queue")
        self.assertEqual(scoped_queue.status_code, 200)
        self.assertNotIn("cross-agency-review-record", scoped_queue.text)
        scoped_telemetry = client.get("/api/v1/documents/telemetry")
        self.assertEqual(scoped_telemetry.json(), telemetry_before_foreign_record.json())
        cross_agency_review = client.post(
            "/api/v1/documents/review-decision",
            json={
                "record_id": "cross-agency-review-record",
                "action": "approve",
                "reviewer_role": "policy_editor",
                "principal_sub": "untrusted-client-subject",
            },
        )
        self.assertEqual(cross_agency_review.status_code, 403)
        self.repo.document_submissions.pop(foreign_record.submission_id)

        # Checklist Grade <= 6.0 lint check
        chk = build_required_documents_checklist(
            self.repo,
            [PersonFact(person_id="p1", age=32, is_primary_applicant=True, monthly_wages_cents=120_000, monthly_unearned_income_cents=0)],
            DwellingAndCaseFacts(jurisdiction="phl", as_of_date=date(2026, 11, 29)),
        )
        self.assertTrue(chk.lint_report.passed)
        self.assertLessEqual(chk.lint_report.flesch_kincaid_grade, 6.0)

        # MCP JSON-RPC tools check
        tool_resp = call_mcp_tool(mcp_srv,
            "evaluate_document_sufficiency",
            {
                "payload": {
                    "jurisdiction": "pa",
                    "as_of_date": "2026-11-29",
                    "document_type": "paystub",
                    "document_effective_date": "2026-11-20",
                    "gross_pay_cents": 90000,
                    "human_confirmed": True,
                }
            },
        )
        self.assertFalse(tool_resp.is_error)
        self.assertEqual(
            tool_resp.structured["sufficiency"]["overall_verdict"], "SAT"
        )

    # Suite 24: Static AST Zero-OCR Guard & Strict 11-Jurisdiction Scope Guard
    def test_24_static_zero_ocr_and_jurisdiction_scope_guard(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        banned_ocr_modules = {"pytesseract", "easyocr", "pdf2image", "pypdfium2", "doctr", "paddleocr"}
        excluded_neighbor_rx = re.compile("".join(chr(c) for c in (48, 68, 97, 116, 97, 49)), flags=re.IGNORECASE)

        # GitHub main's local reader (pypdf text and local Tesseract OCR for the public document
        # check) is the one module allowed to read text locally. The zero-OCR intake path must
        # not import it.
        local_reader = repo_root / "src/policy_system/check_documents/local_document_reading.py"
        for zero_ocr_module in ("document_extraction", "document_ledger", "documents",
                                "ingestion_worker"):
            zero_ocr_src = (repo_root / f"src/policy_system/check_documents/{zero_ocr_module}.py").read_text(
                encoding="utf-8"
            )
            self.assertNotIn("local_document_reading", zero_ocr_src)
        py_files = [p for p in (repo_root / "src").rglob("*.py") if p != local_reader]
        self.assertGreaterEqual(len(py_files), 15)
        # The staff workspace reads uploads with local Tesseract, pypdf and pypdfium2 in this
        # one module only; nothing leaves the server. Every other module stays OCR-free.
        local_reader = repo_root / "src/policy_system/check_documents/local_document_reading.py"
        for p in py_files:
            if p == local_reader:
                continue
            src = p.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root_mod = alias.name.split(".")[0].lower()
                        self.assertNotIn(root_mod, banned_ocr_modules, f"OCR import in {p}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    root_mod = node.module.split(".")[0].lower()
                    self.assertNotIn(root_mod, banned_ocr_modules, f"OCR import in {p}")
                elif (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    # Reads the embedded text of published government policy PDFs to check a
                    # quotation against its source. It never reads applicant documents.
                    and p.relative_to(repo_root).as_posix() not in POLICY_SOURCE_TEXT_READERS
                ):
                    self.assertNotEqual(
                        node.func.attr, "extract_text", f"PDF text-extraction call in {p}"
                    )

        for ext in ("*.py", "*.sql", "*.html", "*.md", "*.yaml", "*.csv"):
            for fp in repo_root.rglob(ext):
                if "__pycache__" in fp.parts:
                    continue
                txt = fp.read_text(encoding="utf-8")
                self.assertIsNone(
                    excluded_neighbor_rx.search(txt),
                    f"Excluded state reference found in {fp}",
                )

    def test_external_model_upload_requires_consent_and_records_authorization(self) -> None:
        repo = SeedSqlMemoryRepository()
        svc = PolicyService(repo)
        app, _ = create_app_and_mcp(lambda: svc)
        from policy_system.work_a_case.staff_access import (
            DocumentUploaderPrincipal,
            require_document_uploader,
        )

        app.dependency_overrides[require_document_uploader] = lambda: DocumentUploaderPrincipal(
            subject="resident-consent-test",
            actor_type="resident",
            organization_id="pa_dhs",
        )
        client = TestClient(app)
        self.assertIn("document owner explicitly agreed", client.get("/openapi.json").text)
        candidate = {
            "document_type": "paystub",
            "confidence_bps": 9300,
            "grounded_fields": [
                {
                    "field_name": "document_effective_date",
                    "raw_display_text": "2026-11-20",
                    "normalized_int_or_iso": "2026-11-20",
                    "confidence_bps": 9200,
                    "box_2d": [90, 75, 160, 540],
                }
            ],
        }
        upload = {
            "file": ("paystub.png", _make_sharp_document_png(), "image/png"),
        }
        base_data = {
            "jurisdiction": "pa",
            "as_of_date": "2026-11-29",
            "document_type": "paystub",
            "extraction_mode": "multimodal_zero_ocr",
            "human_confirmed": "true",
        }
        with patch.object(
            svc.documents._extractor,
            "extract_candidate",
            side_effect=AssertionError("Extraction must stop before an external call."),
        ) as service_extractor:
            with self.assertRaisesRegex(ValueError, "explicit external_ai_consent"):
                svc.evaluate_document(
                    PreClassifiedDocument(
                        jurisdiction="pa",
                        document_type="paystub",
                        extraction_mode="multimodal_zero_ocr",
                    ),
                    raw_bytes=_make_sharp_document_png(),
                    mime_type="image/png",
                )
        service_extractor.assert_not_called()

        with patch.object(
            svc.documents._extractor,
            "extract_candidate",
            return_value=candidate,
        ) as extractor:
            denied = client.post(
                "/api/v1/documents/upload",
                data=base_data,
                files=upload,
            )
            self.assertEqual(denied.status_code, 400)
            extractor.assert_not_called()
            self.assertEqual(svc.documents.submissions, [])

            intent = client.post(
                "/api/v1/documents/upload-intent",
                json={
                    "document": {
                        "jurisdiction": "pa",
                        "extraction_mode": "multimodal_zero_ocr",
                        "external_ai_consent": False,
                    },
                    "expected_mime_type": "image/png",
                    "expected_sha256": "b" * 64,
                },
            )
            self.assertEqual(intent.status_code, 400)
            self.assertEqual(svc.ingestion_queue.list_jobs(), [])

            with patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}):
                approved = client.post(
                    "/api/v1/documents/upload",
                    data={**base_data, "external_ai_consent": "true"},
                    files=upload,
                )
        self.assertEqual(approved.status_code, 200)
        extractor.assert_called_once()
        record = next(
            entry for entry in svc.documents.submissions
            if entry.submission_id == approved.json()["record_id"]
        )
        self.assertTrue(record.external_ai_consent)
        self.assertIsNotNone(record.external_ai_authorization_checked_at)
        self.assertIsNotNone(record.external_ai_consent_event_id)
        self.assertFalse(record.human_confirmed)
        consent_events = [
            event for event in repo.list_operational_audit_events()
            if event["operational_payload"].get("event_type")
            == "EXTERNAL_DOCUMENT_EXTRACTION_CONSENT"
        ]
        self.assertEqual(len(consent_events), 1)

        with (
            patch.object(
                svc.documents._extractor,
                "extract_candidate",
                return_value={"document_type": "W-2", "confidence_bps": 9300, "grounded_fields": []},
            ),
            patch.dict(os.environ, {"POLICY_SYSTEM_AUDIT_LOGGING": "1"}),
        ):
            approved_fti = client.post(
                "/api/v1/documents/upload",
                data={
                    **base_data,
                    "document_type": "W-2",
                    "external_ai_consent": "true",
                },
                files=upload,
            )
        self.assertEqual(approved_fti.status_code, 200)
        fti_record = next(
            entry for entry in svc.documents.fti_extractions
            if entry.fti_extraction_id == approved_fti.json()["record_id"]
        )
        self.assertTrue(fti_record.external_ai_consent)
        self.assertIsNotNone(fti_record.external_ai_authorization_checked_at)
        self.assertIsNotNone(fti_record.external_ai_consent_event_id)
        self.assertFalse(fti_record.human_confirmed)
        self.assertTrue(repo.verify_audit_chain().valid)

    def test_external_document_extraction_fails_without_a_provider(self) -> None:
        from policy_system.check_documents.document_extraction import NativeZeroOcrMultimodalAdapter

        with patch.dict(
            os.environ,
            {"ANTHROPIC_API_KEY": "", "GEMINI_API_KEY": ""},
        ):
            extractor = NativeZeroOcrMultimodalAdapter()
            self.assertIsNone(extractor.configured_provider)
            with self.assertRaisesRegex(RuntimeError, "No external AI provider is configured"):
                extractor.extract_candidate(
                    raw_bytes=_make_sharp_document_png(),
                    mime_type="image/png",
                )


if __name__ == "__main__":
    unittest.main()
