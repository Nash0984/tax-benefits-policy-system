from __future__ import annotations

import io
import json
import tempfile
import time
import unittest
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient

from policy_system.interfaces.cli import main as cli_main
from policy_system.interfaces.http_api import (
    PolicyService,
    QCFNS380ReviewCreateRequest,
    create_app_and_mcp,
)
from policy_system.notices.generator import (
    generate_statutory_notice,
    lint_notice_text,
    load_verified_glossary_subset,
    render_template_placeholders,
    resolve_peer_entry_v3,
    validate_spanish_contraction_swaps,
)
from policy_system.notices.glossary_engine import main as glossary_engine_main
from policy_system.notices.glossary_engine import resolve_inside_base
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository
from policy_system.quality_control.fns380_models import (
    FNS380JurisdictionInapplicableError,
    build_qc_case_review_from_evaluations,
    compute_disposition_deadline,
)
from policy_system.quality_control.fns380_serializers import (
    build_fns380_xml_from_reviews,
    generate_fns380_fy_batch_zip,
    serialize_snapqcs_v10_18,
    validate_fns380_xml,
    validate_snapqcs_v10_18_upload,
)
from policy_system.rules.evaluator import DwellingAndCaseFacts
from policy_system.rules.household_units import PersonFact
from policy_system.rules.staleness import (
    SourceApiUnavailableError,
    audit_sql_parameter_windows,
    check_regulatory_sources,
)
from policy_system.security.authentication import (
    OIDCTokenVerifier,
    export_ec_p256_public_jwk,
    export_rsa_public_jwk,
    sign_oidc_jwt,
)
from policy_system.security.authorization import (
    PROTECTED_RLS_TABLES,
    UserProgramScope,
    verify_rls_catalog_coverage_from_sql,
)
from policy_system.settings import PACKAGE_DIR


class _MockRegulatoryHttpPort:
    def __init__(
        self,
        titles_payload: dict[str, Any],
        fr_payloads: dict[str, dict[str, Any]],
    ) -> None:
        self._titles = titles_payload
        self._fr = fr_payloads

    def fetch_ecfr_titles(self) -> dict[str, Any]:
        return self._titles

    def fetch_federal_register_documents(self, doc_numbers: list[str]) -> dict[str, dict[str, Any]]:
        return {k: self._fr[k] for k in doc_numbers if k in self._fr}


class TestNoticesGlossaryAndQualityControl(unittest.TestCase):
    def setUp(self) -> None:
        import os
        from unittest.mock import patch

        issuer = "https://idp.policy-system.gov"
        audience = "tax-benefits-policy-system"
        env = patch.dict(os.environ, {
            "OIDC_ISSUER_URL": issuer,
            "OIDC_CLIENT_ID": "unit-client",
            "OIDC_CLIENT_SECRET": "unit-client-secret",
            "SESSION_SECRET": "test-session-secret-not-for-deployment",
            "APP_BASE_URL": "https://testserver",
            "OIDC_AUDIENCE": audience,
            "PLATFORM_OWNER_ORGANIZATION_ID": "pa_dhs",
        })
        env.start()
        self.addCleanup(env.stop)
        self.repo = SeedSqlMemoryRepository()
        self.rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.ec_priv = ec.generate_private_key(ec.SECP256R1())
        self.oidc = OIDCTokenVerifier(
            expected_issuer=issuer,
            expected_audience=audience,
            jwks_keys=[
                export_rsa_public_jwk(self.rsa_priv.public_key(), kid="rsa-k1"),
                export_ec_p256_public_jwk(self.ec_priv.public_key(), kid="ec-k1"),
            ],
        )
        verifier_patch = patch(
            "policy_system.security.staff_access._verifier",
            return_value=self.oidc,
        )
        verifier_patch.start()
        self.addCleanup(verifier_patch.stop)
        self.svc = PolicyService(self.repo)
        self.app, self.mcp = create_app_and_mcp(lambda: self.svc)
        self.app.state.oidc_runtime._metadata = {
            "issuer": issuer,
            "jwks_uri": f"{issuer}/jwks.json",
        }
        self.client = TestClient(self.app, base_url="https://testserver")

    # Suite 33: Glossary v3.0.0 Schema Hygiene, Zero Override Tables & Strict 11-Jurisdiction Gate
    def test_33_glossary_v3_schema_hygiene_and_11_jurisdiction_scope(self) -> None:
        subset = load_verified_glossary_subset()
        self.assertEqual(subset["upstream_schema_version"], "4.0.0")
        self.assertEqual(subset["lint_spec"]["schema_version"], "4.0.0")
        self.assertEqual(
            subset["upstream_bundle_sha256"],
            "ef8bf9e382db511e9e94bef06d1b59512dea709d0b902732f163f0cadb57143f",
        )
        self.assertNotIn("jurisdiction_overrides", subset)

        expected_11 = {"us", "pa", "phl", "ny", "nyc", "ca", "va", "dc", "nm", "tx", "pr"}
        self.assertEqual(len(subset["active_jurisdictions"]), 61)
        self.assertTrue(expected_11.issubset(set(subset["active_jurisdictions"])))

        # Verify zero out-of-scope upstream codes (US-AK, US-HI, US-MI, US-UT) or legacy v2 files
        repo_root = Path(__file__).resolve().parents[1]
        self.assertFalse((repo_root / "src" / "policy_system" / "data" / "glossary_v2_subset.json").exists())
        for ent in subset["entries"]:
            self.assertIn(ent["jurisdiction_code"], set(subset["active_jurisdictions"]))
            for nu in ent.get("not_used_in", []):
                self.assertIn(nu, set(subset["active_jurisdictions"]))

        # Verify zero hardcoded digits outside {placeholder} slots in render_template_placeholders
        with self.assertRaisesRegex(ValueError, "hardcoded digits"):
            render_template_placeholders("You have 10 days to send {missing_fields}.", {"missing_fields": "pay"})

    # Suite 34: Peer Replacement (replaces_entry_id) & Dynamic SQL Parameter Placeholder Binding
    def test_34_peer_replacement_and_dynamic_sql_parameter_rendering(self) -> None:
        # Puerto Rico ('pr') replaces federal 'snap-allotment' with 'pr-pan-benefit' under 7 U.S.C. 2028
        pr_res = resolve_peer_entry_v3("snap-allotment", "pr")
        self.assertEqual(pr_res["entry"]["entry_id"], "pr-pan-benefit")
        self.assertEqual(pr_res["replaced_federal_entry_id"], "snap-allotment")

        # Pennsylvania ('pa' and 'phl') replaces 'tax-eitc' with 'pa-wptc' while keeping 'pa-tax-forgiveness' additive
        pa_eitc = resolve_peer_entry_v3("tax-eitc", "phl")
        self.assertEqual(pa_eitc["entry"]["entry_id"], "pa-wptc")
        pa_sp = resolve_peer_entry_v3("pa-tax-forgiveness", "pa")
        self.assertIsNone(pa_sp["entry"]["replaces_entry_id"])

        # Out-of-window date fails closed when resolving SQL parameters for notice generation
        members = [
            PersonFact(
                person_id="p1",
                age=32,
                is_primary_applicant=True,
                monthly_wages_cents=120_000,
                monthly_unearned_income_cents=0,
            )
        ]
        out_of_window_case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(1999, 1, 1),
            monthly_rent_or_mortgage_cents=80_000,
        )
        with self.assertRaises(ValueError):
            generate_statutory_notice(self.repo, "SNAP", members, out_of_window_case)

    # Suite 35: Bilingual (en / es / bilingual) Notices, Fernandez-Huerta >= 60.0, PR Mismatch & Fact Preservation
    def test_35_bilingual_notices_fernandez_huerta_pr_guard_and_fact_preservation(self) -> None:
        subset = load_verified_glossary_subset()
        self.assertEqual(validate_spanish_contraction_swaps(subset["lint_spec"]), [])

        members = [
            PersonFact(
                person_id="p1",
                age=35,
                is_primary_applicant=True,
                monthly_wages_cents=180_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=7,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        pa_case = DwellingAndCaseFacts(
            jurisdiction="phl",
            as_of_date=date(2026, 11, 29),
            monthly_rent_or_mortgage_cents=110_000,
            has_heating_cooling_or_liheap_gt_20=True,
        )

        # Side-by-side bilingual notice passes both English FK <= 6.0 and Spanish FH >= 60.0 + zero dropped facts
        bi_notice = generate_statutory_notice(
            self.repo,
            "SNAP",
            members,
            pa_case,
            language="bilingual",
        )
        self.assertEqual(bi_notice.language, "bilingual")
        self.assertTrue(bi_notice.lint_report.passed)
        self.assertLessEqual(bi_notice.lint_report.flesch_kincaid_grade, 6.0)
        self.assertIsNotNone(bi_notice.spanish_lint_report)
        assert bi_notice.spanish_lint_report is not None
        self.assertTrue(bi_notice.spanish_lint_report.passed)
        self.assertGreaterEqual(bi_notice.spanish_lint_report.fernandez_huerta_score or 0.0, 60.0)
        self.assertEqual(bi_notice.spanish_lint_report.dropped_facts, [])
        self.assertIn("7 CFR sec. 272.4(b)", bi_notice.statutory_citations)
        self.assertIn("42 CFR sec. 435.905(b)", bi_notice.statutory_citations)

        # Puerto Rico ('pr') blocks mainland SNAP / ABAWD acronyms in resident copy and uses PAN under 7 U.S.C. 2028
        pr_bad = lint_notice_text(
            ["Your SNAP allotment under ABAWD rules starts today."],
            language="en",
            jurisdiction="pr",
        )
        self.assertFalse(pr_bad.passed)
        self.assertTrue(any(i.rule_id.startswith("jurisdiction_mismatch:pr") for i in pr_bad.issues))

        pr_case = DwellingAndCaseFacts(
            jurisdiction="pr",
            as_of_date=date(2026, 11, 29),
            monthly_rent_or_mortgage_cents=50_000,
        )
        pr_es_notice = generate_statutory_notice(self.repo, "SNAP", members, pr_case, language="es")
        self.assertTrue(pr_es_notice.lint_report.passed)
        self.assertIn("7 U.S.C. 2028", pr_es_notice.statutory_citations)
        self.assertIn("PAN", pr_es_notice.action_headline)

        # Fact preservation gate blocks Spanish rewrite that drops a dollar amount or date from reference text
        dropped_lint = lint_notice_text(
            ["Su hogar recibe ayuda cada mes."],
            language="es",
            jurisdiction="pa",
            reference_source_text="Your home gets $546.00 each month starting 2026-11-29.",
        )
        self.assertFalse(dropped_lint.passed)
        self.assertIn("$546.00", dropped_lint.dropped_facts)
        self.assertIn("2026-11-29", dropped_lint.dropped_facts)

        # Verify /notices HTML route renders bilingual mode cleanly
        resp = self.client.get("/notices?jurisdiction=phl&program=SNAP&lang=bilingual")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Aviso en Espanol", resp.text)

    # Suite 36: Offline SQL Parameter Window Auditor (check-windows) Across 449+ Parameters
    def test_36_offline_sql_parameter_window_auditor_and_cli(self) -> None:
        rep_dec = audit_sql_parameter_windows(self.repo, as_of_date=date(2026, 12, 7), warn_within_days=60)
        self.assertGreaterEqual(rep_dec.total_parameters_checked, 620)
        self.assertGreaterEqual(rep_dec.active_count, 410)
        self.assertEqual(rep_dec.expiring_soon_count, 0)
        self.assertEqual(rep_dec.expired_count, 0)
        self.assertEqual(rep_dec.deprecated_retired_count, 1)
        self.assertEqual(rep_dec.pending_agency_publication_count, 2)

        # Within 30 days of Sept 30, 2027 FY2027 SNAP boundary -> flags expiring_soon_count > 0
        rep_sep = audit_sql_parameter_windows(self.repo, as_of_date=date(2027, 9, 15), warn_within_days=30)
        self.assertGreater(rep_sep.expiring_soon_count, 0)

        # Far future date beyond seeded windows -> flags expired_count > 0
        rep_fut = audit_sql_parameter_windows(self.repo, as_of_date=date(2035, 1, 15), warn_within_days=30)
        self.assertGreater(rep_fut.expired_count, 0)

        # CLI check-windows exits 0; /studio renders window summary
        rc = cli_main(["check-windows", "--seed-sql-dev", "--as-of", "2026-12-01"])
        self.assertEqual(rc, 0)
        st_resp = self.client.get("/studio?jurisdiction=pa&as_of=2026-11-29")
        self.assertEqual(st_resp.status_code, 200)
        self.assertIn("Stored figures in effect on", st_resp.text)

    # Suite 37: Live eCFR & Federal Register Staleness Monitor (check-sources) + Air-Gapped Exit Code 2
    def test_37_ecfr_and_federal_register_staleness_monitor_and_offline_exit_code_2(self) -> None:
        # 1. All CFR titles up-to-date prior to checked_date and zero FR corrections -> 0 stale items
        fresh_port = _MockRegulatoryHttpPort(
            titles_payload={
                "titles": [
                    {"number": 7, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-01"},
                    {"number": 20, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-01"},
                    {"number": 26, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-01"},
                    {"number": 42, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-01"},
                    {"number": 45, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-01"},
                ]
            },
            fr_payloads={
                "2026-00755": {"publication_date": "2026-01-17", "corrections": []},
                "2026-08326": {"publication_date": "2026-04-29", "corrections": []},
                "2026-11094": {"publication_date": "2026-06-02", "corrections": []},
                "C1-2026-11094": {"publication_date": "2026-06-15", "corrections": []},
            },
        )
        fresh_rep = check_regulatory_sources(
            self.repo,
            as_of_date=date(2026, 12, 1),
            http_port=fresh_port,
            record_audit=True,
        )
        self.assertEqual(fresh_rep.live_api_status, "LIVE_VERIFIED")
        self.assertEqual(fresh_rep.stale_cfr_count, 0)
        self.assertEqual(fresh_rep.fr_review_needed_count, 0)
        self.assertIsNotNone(fresh_rep.audit_event_id)

        # 2. Title 7 amended after checked_date + FR correction published -> flags STALE_AUTHORITY_REVIEW_REQUIRED
        stale_port = _MockRegulatoryHttpPort(
            titles_payload={
                "titles": [
                    {"number": 7, "latest_amended_on": "2026-12-15", "up_to_date_as_of": "2026-12-16"},
                    {"number": 20, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-16"},
                    {"number": 26, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-16"},
                    {"number": 42, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-16"},
                    {"number": 45, "latest_amended_on": "2026-10-01", "up_to_date_as_of": "2026-12-16"},
                ]
            },
            fr_payloads={
                "2026-00755": {"publication_date": "2026-01-17", "corrections": []},
                "2026-08326": {
                    "publication_date": "2026-04-29",
                    "corrections": [{"document_number": "C1-2026-08326"}],
                },
                "2026-11094": {"publication_date": "2026-06-02", "corrections": []},
                "C1-2026-11094": {"publication_date": "2026-06-15", "corrections": []},
            },
        )
        stale_rep = check_regulatory_sources(
            self.repo,
            as_of_date=date(2026, 12, 16),
            http_port=stale_port,
        )
        self.assertGreater(stale_rep.stale_cfr_count, 0)
        self.assertEqual(stale_rep.fr_review_needed_count, 1)

        # 3. Offline / air-gapped CLI check-sources exits cleanly with return code 2; HTTP endpoint returns OFFLINE_SKIPPED
        class _OfflinePort:
            def fetch_ecfr_titles(self) -> dict[str, Any]:
                raise SourceApiUnavailableError("Air-gapped sandbox: live eCFR unreachable")

            def fetch_federal_register_documents(self, doc_numbers: list[str]) -> dict[str, dict[str, Any]]:
                raise SourceApiUnavailableError("Air-gapped sandbox")

        off_rep = check_regulatory_sources(
            self.repo,
            as_of_date=date(2026, 12, 1),
            http_port=_OfflinePort(),
            allow_offline_fallback=True,
        )
        self.assertEqual(off_rep.live_api_status, "OFFLINE_SKIPPED")
        rc_off = cli_main(["check-sources", "--seed-sql-dev", "--offline", "--as-of", "2026-12-07"])
        self.assertEqual(rc_off, 2)

    # Suite 38: FNS-380-1 Rules-as-Code Variance Math ($59 FY2027 Tolerance), XML Validation, PR Guard & 12-Month ZIP
    def test_38_fns380_rules_as_code_variance_xml_and_batch_zip(self) -> None:
        agency_members = [
            PersonFact(
                person_id="p1",
                age=33,
                is_primary_applicant=True,
                monthly_wages_cents=120_000,
                monthly_unearned_income_cents=0,
            ),
            PersonFact(
                person_id="c1",
                age=6,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
            ),
        ]
        # QC field investigation discovers $450/mo unreported wages -> allotment variance exceeds $59 FY2027 tolerance
        qc_members = [
            PersonFact(
                person_id="p1",
                age=33,
                is_primary_applicant=True,
                monthly_wages_cents=165_000,
                monthly_unearned_income_cents=0,
            ),
            agency_members[1],
        ]
        pa_case = DwellingAndCaseFacts(
            jurisdiction="phl",
            as_of_date=date(2026, 11, 15),
            monthly_rent_or_mortgage_cents=95_000,
            has_heating_cooling_or_liheap_gt_20=True,
        )

        rev_err = build_qc_case_review_from_evaluations(
            repo=self.repo,
            review_id="rev-pa-1",
            review_number="000101",
            sample_month="11/2026",
            case_id=501,
            agency_members=agency_members,
            agency_case=pa_case,
            qc_verified_members=qc_members,
            qc_verified_case=pa_case,
            original_caseworker_sub="worker-pa-1",
            qc_reviewer_sub="qc-pa-1",
            contact_email="hoh@example.org",
            section_e_case_narrative="Verified November paystubs via employer collateral contact.",
            section_f_worksheet_narrative="Element 311 earned income variance exceeds $59 tolerance.",
        )
        self.assertEqual(rev_err.state_postal_code, "PA")
        self.assertEqual(rev_err.state_fips_code, "42")
        self.assertEqual(rev_err.tolerance_cents, 5_900)
        self.assertTrue(rev_err.is_payment_error)
        self.assertEqual(rev_err.finding_type, "overissuance")
        self.assertGreater(rev_err.variance_cents, 5_900)

        # Minor $20/mo wage difference -> allotment difference <= $59 tolerance -> is_payment_error == False!
        qc_minor = [
            PersonFact(
                person_id="p1",
                age=33,
                is_primary_applicant=True,
                monthly_wages_cents=122_000,
                monthly_unearned_income_cents=0,
            ),
            agency_members[1],
        ]
        rev_tol = build_qc_case_review_from_evaluations(
            repo=self.repo,
            review_id="rev-pa-2",
            review_number="000102",
            sample_month="11/2026",
            case_id=502,
            agency_members=agency_members,
            agency_case=pa_case,
            qc_verified_members=qc_minor,
            qc_verified_case=pa_case,
            original_caseworker_sub="worker-pa-1",
            qc_reviewer_sub="qc-pa-1",
        )
        self.assertFalse(rev_tol.is_payment_error)
        self.assertEqual(rev_tol.finding_type, "no_error")
        self.assertEqual(rev_tol.error_amount_cents, 0)

        # Build & validate FNS-380-1 XML + 12-month FY2027 batch ZIP
        xml_res = build_fns380_xml_from_reviews("phl", 2027, "11/2026", [rev_err, rev_tol])
        self.assertEqual(validate_fns380_xml(xml_res.xml), [])
        self.assertEqual(xml_res.review_count, 2)
        self.assertEqual(xml_res.payment_error_count, 1)
        self.assertIn("<ContactEmail>hoh@example.org</ContactEmail>", xml_res.xml)
        self.assertNotIn("<SSN>", xml_res.xml)

        # SSN in narrative is scrubbed/rejected fail-closed
        with self.assertRaises(ValueError):
            build_qc_case_review_from_evaluations(
                repo=self.repo,
                review_id="rev-ssn",
                review_number="000103",
                sample_month="11/2026",
                case_id=503,
                agency_members=agency_members,
                agency_case=pa_case,
                qc_verified_members=agency_members,
                qc_verified_case=pa_case,
                original_caseworker_sub="worker-pa-1",
                qc_reviewer_sub="qc-pa-1",
                section_e_case_narrative="Applicant SSN 123-45-6789 typed in narrative",
            )

        # Puerto Rico ('pr') fails closed under 7 U.S.C. 2028 PAN block grant
        pr_case = DwellingAndCaseFacts(jurisdiction="pr", as_of_date=date(2026, 11, 15))
        with self.assertRaises(FNS380JurisdictionInapplicableError):
            build_qc_case_review_from_evaluations(
                repo=self.repo,
                review_id="rev-pr",
                review_number="000104",
                sample_month="11/2026",
                case_id=504,
                agency_members=agency_members,
                agency_case=pr_case,
                qc_verified_members=agency_members,
                qc_verified_case=pr_case,
                original_caseworker_sub="worker-pr-1",
                qc_reviewer_sub="qc-pr-1",
            )

        zip_bytes = generate_fns380_fy_batch_zip(
            jurisdiction_code="pa",
            federal_fiscal_year=2027,
            reviews_by_sample_month={"11/2026": [rev_err, rev_tol]},
        )
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            self.assertEqual(zf.namelist(), ["FNS-380-1-PA-11-2026.xml"])

    # Suite 39: SNAPQCS v10.18 Variable-Length Serializer, SC010..SC160 Sanity Checks & 115-Day Clock
    def test_39_snapqcs_v10_18_serializer_sc010_sc160_and_115_day_clock(self) -> None:
        members = [
            PersonFact(person_id="p1", age=30, is_primary_applicant=True, monthly_wages_cents=150_000, monthly_unearned_income_cents=0),
            PersonFact(person_id="c1", age=5, parent_ids=["p1"], monthly_wages_cents=0, monthly_unearned_income_cents=0),
        ]
        pa_case = DwellingAndCaseFacts(
            jurisdiction="pa",
            as_of_date=date(2026, 11, 15),
            monthly_rent_or_mortgage_cents=90_000,
            has_heating_cooling_or_liheap_gt_20=True,
        )
        rev = build_qc_case_review_from_evaluations(
            repo=self.repo,
            review_id="rev-snapqcs-1",
            review_number="012345",
            sample_month="11/2026",
            case_id=601,
            agency_members=members,
            agency_case=pa_case,
            qc_verified_members=members,
            qc_verified_case=pa_case,
            original_caseworker_sub="wk-1",
            qc_reviewer_sub="qc-1",
            section_e_case_narrative="Line 1 {braces} and newline\nLine 2",
        )
        upload_txt = serialize_snapqcs_v10_18("pa", 2027, [rev], case_type="$Active", allow_non_official_sandbox_preview=True)
        self.assertTrue(upload_txt.startswith("$Active\n012345\n"))
        self.assertTrue(upload_txt.endswith("$TRAIL$2027$42$PENNSYLVANIA$1"))
        val_ok = validate_snapqcs_v10_18_upload(upload_txt, authorized_state_fips="42")
        self.assertTrue(val_ok.passed)

        # Inject orphan extended person rowIdx {380.111R.PersonNumber:7} -> SC160 must catch it!
        bad_sc160_txt = upload_txt.replace(
            "$TRAIL$2027$42$PENNSYLVANIA$1",
            "{380.111R.PersonNumber:7}08\n$TRAIL$2027$42$PENNSYLVANIA$1",
        )
        val_sc160 = validate_snapqcs_v10_18_upload(bad_sc160_txt, authorized_state_fips="42")
        self.assertFalse(val_sc160.passed)
        codes = {i.code for i in val_sc160.issues}
        self.assertIn("SC160", codes)

        # Inject wrong reviewCount in $TRAIL -> SC090 catches it
        bad_sc090 = validate_snapqcs_v10_18_upload(
            upload_txt.replace("$TRAIL$2027$42$PENNSYLVANIA$1", "$TRAIL$2027$42$PENNSYLVANIA$9"),
            authorized_state_fips="42",
        )
        self.assertIn("SC090", {i.code for i in bad_sc090.issues})

        # Verify 115-day disposition clock under 7 CFR 275.21(b)(2) + arbitration penalty under 7 CFR 275.3(c)(4)
        # Nov 2026 ends 2026-11-30; +115 days = 2027-03-25
        clk_ontime = compute_disposition_deadline("11/2026", completed_date=date(2027, 3, 25))
        self.assertEqual(clk_ontime.disposition_deadline_date, date(2027, 3, 25))
        self.assertFalse(clk_ontime.is_overdue_115_day_clock)
        self.assertEqual(clk_ontime.arbitration_window_days_remaining, 20)

        clk_late = compute_disposition_deadline("11/2026", completed_date=date(2027, 3, 30))
        self.assertTrue(clk_late.is_overdue_115_day_clock)
        self.assertEqual(clk_late.days_overdue, 5)
        self.assertEqual(clk_late.arbitration_window_days_remaining, 15)

    # Suite 40: QC Reviewer RBAC, Caseworker-vs-QC SoD (7 CFR 275.11) & PostgreSQL FORCE ROW LEVEL SECURITY
    def test_40_qc_reviewer_rbac_sod_and_postgres_force_rls(self) -> None:
        # 1. Verify all 10 tables (including qc_case_reviews & regulatory_staleness_runs) pass FORCE RLS DDL check
        self.assertEqual(len(PROTECTED_RLS_TABLES), 13)
        rls_rep = verify_rls_catalog_coverage_from_sql()
        self.assertTrue(rls_rep.passed, rls_rep.detail)

        now_s = int(time.time())

        def _tok(sub: str, role: str, agency: str, aal: str = "AAL2") -> str:
            return sign_oidc_jwt(
                {
                    "iss": "https://idp.policy-system.gov",
                    "sub": sub,
                    "aud": "tax-benefits-policy-system",
                    "agency_id": agency,
                    "role_code": role,
                    "acr": aal,
                    "amr": ["pwd", "fido2_hw"],
                    "irc_authorities": [],
                    "auth_time": now_s - 10,
                    "iat": now_s - 10,
                    "exp": now_s + 1800,
                    "nonce": f"qc-{sub}-{time.time_ns()}",
                },
                self.ec_priv,
                kid="ec-k1",
                alg="ES256",
            )

        # Grant qc_certified=True to qc-pa-1, and qc_certified=False to qc-uncertified
        self.svc.rbac.set_user_program_scopes(
            [
                UserProgramScope(agency_id="pa_dhs", principal_sub="qc-pa-1", program_code="SNAP", access_level="approve", qc_certified=True),
                UserProgramScope(agency_id="pa_dhs", principal_sub="qc-uncert", program_code="SNAP", access_level="view", qc_certified=False),
            ]
        )

        members = [PersonFact(person_id="p1", age=29, is_primary_applicant=True, monthly_wages_cents=130_000, monthly_unearned_income_cents=0)]
        pa_case = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 11, 15), monthly_rent_or_mortgage_cents=80_000)
        payload = QCFNS380ReviewCreateRequest(
            review_id="rev-rls-pa",
            review_number="055001",
            sample_month="11/2026",
            case_id=901,
            agency_id="pa_dhs",
            original_caseworker_sub="worker-pa-9",
            qc_reviewer_sub="qc-pa-1",
            agency_members=members,
            agency_case=pa_case,
            qc_verified_members=members,
            qc_verified_case=pa_case,
        ).model_dump()

        # Self-review SoD violation (worker-pa-9 trying to QC own case even if elevated to supervisor) -> 403!
        tok_same = _tok("worker-pa-9", "supervisor", "pa_dhs")
        r_sod = self.client.post(
            "/api/v1/qc/fns380/reviews",
            json=json.loads(json.dumps(payload, default=str)),
            headers={"Authorization": f"Bearer {tok_same}"},
        )
        self.assertEqual(r_sod.status_code, 403)

        # Uncertified QC reviewer blocked -> 403!
        tok_uncert = _tok("qc-uncert", "qc_reviewer", "pa_dhs")
        r_uncert = self.client.post(
            "/api/v1/qc/fns380/reviews",
            json=json.loads(json.dumps(payload, default=str)),
            headers={"Authorization": f"Bearer {tok_uncert}"},
        )
        self.assertEqual(r_uncert.status_code, 403)

        # Certified PA QC reviewer succeeds -> 200!
        tok_qc_pa = _tok("qc-pa-1", "qc_reviewer", "pa_dhs")
        r_ok = self.client.post(
            "/api/v1/qc/fns380/reviews",
            json=json.loads(json.dumps(payload, default=str)),
            headers={"Authorization": f"Bearer {tok_qc_pa}"},
        )
        self.assertEqual(r_ok.status_code, 200)

        # Cross-agency TX QC reviewer sees ZERO PA QC reviews under RLSRowFilter!
        tok_qc_tx = _tok("qc-tx-1", "qc_reviewer", "tx_hhsc")
        r_tx_list = self.client.get(
            "/api/v1/qc/fns380/reviews",
            headers={"Authorization": f"Bearer {tok_qc_tx}"},
        )
        self.assertEqual(r_tx_list.status_code, 200)
        self.assertEqual(r_tx_list.json(), [])

        # PA QC reviewer sees the 1 PA review and exports both XML and SNAPQCS v10.18!
        r_pa_xml = self.client.post(
            "/api/v1/qc/fns380/xml",
            json={"jurisdiction_code": "pa", "federal_fiscal_year": 2027, "sample_month": "11/2026"},
            headers={"Authorization": f"Bearer {tok_qc_pa}"},
        )
        self.assertEqual(r_pa_xml.status_code, 200)
        self.assertEqual(r_pa_xml.json()["review_count"], 1)

        r_pa_snapqcs_quar = self.client.post(
            "/api/v1/qc/fns380/snapqcs",
            json={"jurisdiction_code": "pa", "federal_fiscal_year": 2027, "sample_month": "11/2026"},
            headers={"Authorization": f"Bearer {tok_qc_pa}"},
        )
        self.assertEqual(r_pa_snapqcs_quar.status_code, 409)
        r_pa_snapqcs = self.client.post(
            "/api/v1/qc/fns380/snapqcs",
            json={"jurisdiction_code": "pa", "federal_fiscal_year": 2027, "sample_month": "11/2026", "allow_non_official_sandbox_preview": True},
            headers={"Authorization": f"Bearer {tok_qc_pa}"},
        )
        self.assertEqual(r_pa_snapqcs.status_code, 200)
        self.assertIn("$TRAIL$2027$42$PENNSYLVANIA$1", r_pa_snapqcs.json()["upload_text"])


    def test_41_glossary_engine_file_paths_stay_inside_the_base_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            base = Path(tmpd) / "work"
            base.mkdir()
            letter = base / "letter.txt"
            letter.write_text("Your SNAP case is closed.", encoding="utf-8")
            outside = Path(tmpd) / "outside.txt"
            outside.write_text("Not for the linter.", encoding="utf-8")
            (base / "link.txt").symlink_to(outside)

            # Relative paths read from the base folder; the resolved file stays inside it.
            self.assertEqual(resolve_inside_base("letter.txt", base), letter.resolve())
            for escaping in ("../outside.txt", str(outside), "link.txt"):
                with self.assertRaises(PermissionError, msg=escaping):
                    resolve_inside_base(escaping, base)

            # --decode @file, --lint-files and --output all refuse paths outside --base-dir.
            schema = ["--schema-dir", str(PACKAGE_DIR / "data" / "glossary")]
            with self.assertRaises(PermissionError):
                glossary_engine_main([*schema, "--base-dir", str(base), "--decode", "@../outside.txt"])
            with self.assertRaises(PermissionError):
                glossary_engine_main([*schema, "--base-dir", str(base), "--lint-files", "../outside.txt"])
            with self.assertRaises(PermissionError):
                glossary_engine_main(
                    [*schema, "--base-dir", str(base), "--lint-files", "letter.txt", "--output", "../report.json"]
                )
            self.assertFalse((Path(tmpd) / "report.json").exists())

            # A folder lint reads every notice file inside the folder and writes the report there.
            (base / "link.txt").unlink()
            rc = glossary_engine_main(
                [*schema, "--base-dir", str(base), "--lint-files", ".", "--fail-on", "none", "--output", "out/report.json"]
            )
            self.assertEqual(rc, 0)
            report = json.loads((base / "out" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual([f["file"] for f in report["files"]], ["letter.txt"])

if __name__ == "__main__":
    unittest.main()
