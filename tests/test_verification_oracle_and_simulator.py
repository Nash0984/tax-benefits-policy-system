"""End-to-end verification of Tax and Benefits Policy Navigator Verification, Proof-Carrying Oracle, and Statutory Diff Simulator."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from policy_system.check_documents.calibration import (
    DOC010_HARD_FLOOR_BPS,
    DOC011_BASE_FLOOR_BPS,
    QCErrorCluster,
    compute_wilson_lcb_bps,
    sign_qc_digest_attestation,
    verify_and_build_calibration_policy,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluator,
    resolve_scaled_fpl_monthly_cents,
)
from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.decide_eligibility.rules.staleness import audit_sql_parameter_windows
from policy_system.decide_eligibility.verification.oracle import (
    OracleCallerContext,
    OracleProveRequest,
    verify_proof_carrying_bundle,
)
from policy_system.sign_in_and_access.authentication import OIDCPrincipal
from policy_system.sign_in_and_access.authorization import (
    PROTECTED_RLS_TABLES,
    verify_rls_catalog_coverage_from_sql,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.cli import main as cli_main
from policy_system.work_a_case.notices.glossary import (
    GLOSSARY_V4_BUNDLE_SHA256,
    list_glossary_terms,
    load_glossary_v4_repository,
)
from policy_system.work_a_case.quality_control.fns380_models import (
    FNS380ScopeBoundaryError,
    build_qc_case_review_from_evaluations,
)
from policy_system.work_a_case.quality_control.fns380_serializers import serialize_snapqcs_v10_18
from policy_system.work_a_case.quality_control.statutory_diff import (
    StagedParameterCandidate,
    build_staged_parameter_record,
    promote_staged_parameters_aal3,
    run_statutory_diff_simulation,
)


class TestVerificationOracleAndSimulator(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.repo = SeedSqlMemoryRepository()
        cls.svc = PolicyService(cls.repo)
        cls.app, cls.mcp = create_app_and_mcp(lambda: cls.svc)
        cls.client = TestClient(cls.app)

    def test_01_all_61_jurisdictions_and_territory_municipal_chains(self) -> None:
        jurs = self.repo.list_jurisdictions()
        codes = {j.code for j in jurs}
        self.assertEqual(len(codes), 61)
        for sample in ("us", "pa", "phl", "il", "chi", "cook", "ny", "nyc", "md", "in", "wi", "pr", "gu", "vi", "as", "mp"):
            self.assertIn(sample, codes)

        # Municipal -> State -> Federal inheritance chains
        self.assertEqual(self.repo.jurisdiction_chain("phl"), ["phl", "pa", "us"])
        self.assertEqual(self.repo.jurisdiction_chain("chi"), ["chi", "il", "us"])
        self.assertEqual(self.repo.jurisdiction_chain("cook"), ["cook", "il", "us"])
        self.assertEqual(self.repo.jurisdiction_chain("nyc"), ["nyc", "ny", "us"])

        # Block-grant territories (PR, AS, MP) do not inherit mainland SNAP from US
        for bg_code in ("pr", "as", "mp"):
            self.assertEqual(self.repo.jurisdiction_chain(bg_code), [bg_code])

        # Indiana BBCE ended July 1, 2026 -> 13000 bps (130% FPL)
        in_res = self.repo.resolve_parameters("in", date(2026, 12, 7), [("snap_gross_limit_bps", "default")])
        self.assertEqual(in_res[("snap_gross_limit_bps", "default")].value_int, 13000)

        # Maryland SNAP BBCE -> 20000 bps (200% FPL) and Medicaid expansion -> 13800 bps
        md_res = self.repo.resolve_parameters(
            "md",
            date(2026, 12, 7),
            [("snap_gross_limit_bps", "default"), ("medicaid_adult_magi_limit_bps", "default")],
        )
        self.assertEqual(md_res[("snap_gross_limit_bps", "default")].value_int, 20000)
        self.assertEqual(md_res[("medicaid_adult_magi_limit_bps", "default")].value_int, 13800)

    def test_02_ty2027_rollover_schedule_and_zero_expired_windows(self) -> None:
        for check_dt in (date(2026, 12, 7), date(2027, 1, 15)):
            rep = audit_sql_parameter_windows(self.repo, as_of_date=check_dt, warn_within_days=60)
            self.assertEqual(rep.expired_count, 0, f"Unexpected expired params on {check_dt}")
            self.assertEqual(rep.expiring_soon_count, 0, f"Unexpected expiring_soon params on {check_dt}")
            # One retired series (Pennsylvania's EITC cap), 17 tax bracket series that Ohio, Oklahoma
            # and South Carolina dropped from their 2026 schedules (migration 037), and the federal CCDF
            # co-payment cap, rescinded July 13, 2026 (migration 046). From January 1, 2027 also the
            # ten Saver's Credit limit series, which the Saver's Match replaced (migration 057).
            self.assertEqual(rep.deprecated_retired_count, 19 if check_dt.year == 2026 else 29)
            self.assertEqual(rep.pending_agency_publication_count, 2)

        self.assertEqual(
            cli_main(["check-windows", "--seed-sql-dev", "--as-of", "2026-12-07", "--fail-on-expired"]),
            0,
        )
        self.assertEqual(
            cli_main(["check-windows", "--seed-sql-dev", "--as-of", "2027-01-15", "--fail-on-expired"]),
            0,
        )

        # Verify CY2027 SSI Federal Benefit Rate ($1,029 individual / $1,544 couple)
        ssi_res = self.repo.resolve_parameters(
            "us",
            date(2027, 1, 15),
            [("ssi_fbr_monthly_cents", "individual"), ("ssi_fbr_monthly_cents", "couple")],
        )
        self.assertEqual(ssi_res[("ssi_fbr_monthly_cents", "individual")].value_int, 102_900)
        self.assertEqual(ssi_res[("ssi_fbr_monthly_cents", "couple")].value_int, 154_400)

        # Verify VA HB 30 20% refundable state EITC active through TY2029 ([2027-01-01, 2030-01-01))
        for va_dt in (date(2027, 6, 1), date(2028, 6, 1), date(2029, 6, 1)):
            va_res = self.repo.resolve_parameters("va", va_dt, [("state_eitc_match_bps", "default")])
            self.assertEqual(va_res[("state_eitc_match_bps", "default")].value_int, 2000)

        # Verify snap_fy vs hhs_annual FPL calendar dimension support
        fpl_snap, _, err_s = resolve_scaled_fpl_monthly_cents(
            self.repo, "pa", date(2026, 12, 7), 3, calendar_kind="snap_fy"
        )
        fpl_hhs, _, err_h = resolve_scaled_fpl_monthly_cents(
            self.repo, "pa", date(2026, 12, 7), 3, calendar_kind="hhs_annual"
        )
        self.assertIsNone(err_s)
        self.assertIsNone(err_h)
        self.assertIsNotNone(fpl_snap)
        self.assertEqual(fpl_snap, fpl_hhs)

    def test_03_dc_eitc_qualifying_child_split_and_pa_wptc_retired_cap(self) -> None:
        ev = MultiProgramEvaluator(self.repo)
        # DC household with 1 qualifying child -> 85% of federal EITC (8500 bps)
        dc_parent_child = [
            PersonFact(
                person_id="p1",
                age=32,
                is_primary_applicant=True,
                monthly_wages_cents=180_000,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=0,
                tax_filer_status="filer",
            ),
            PersonFact(
                person_id="c1",
                age=7,
                parent_ids=["p1"],
                monthly_wages_cents=0,
                monthly_unearned_income_cents=0,
                months_in_home=12,
                tax_filer_status="non_filer",
                claimed_as_dependent_by="p1",
            ),
        ]
        dc_res_qc = ev.evaluate_all(
            dc_parent_child,
            DwellingAndCaseFacts(jurisdiction="dc", as_of_date=date(2027, 2, 15)),
        )
        fed_qc = next(r for r in dc_res_qc.results if r.program == "EITC")
        state_qc = next(r for r in dc_res_qc.results if r.program == "State Earned Income Tax Credit")
        self.assertGreater(fed_qc.annual_amount_cents, 0)
        self.assertEqual(state_qc.annual_amount_cents, (fed_qc.annual_amount_cents * 8500 + 5000) // 10000)

        # DC childless worker -> 100% statutory match dimension (10000 bps)
        dc_single = [
            PersonFact(
                person_id="p1",
                age=32,
                is_primary_applicant=True,
                monthly_wages_cents=110_000,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=0,
                tax_filer_status="filer",
            )
        ]
        dc_res_cl = ev.evaluate_all(
            dc_single,
            DwellingAndCaseFacts(jurisdiction="dc", as_of_date=date(2027, 2, 15)),
        )
        fed_cl = next(r for r in dc_res_cl.results if r.program == "EITC")
        state_cl = next(r for r in dc_res_cl.results if r.program == "State Earned Income Tax Credit")
        self.assertGreater(fed_cl.annual_amount_cents, 0)
        self.assertEqual(state_cl.annual_amount_cents, fed_cl.annual_amount_cents)

        # PA Working Pennsylvanians Tax Credit -> 10% of federal EITC with 3 kids (> $805 legacy cap!)
        pa_3kids = [
            PersonFact(
                person_id="p1",
                age=35,
                is_primary_applicant=True,
                monthly_wages_cents=180_000,
                monthly_unearned_income_cents=0,
                annual_investment_income_cents=0,
                tax_filer_status="filer",
            ),
            PersonFact(person_id="c1", age=4, parent_ids=["p1"], months_in_home=12, tax_filer_status="non_filer", claimed_as_dependent_by="p1"),
            PersonFact(person_id="c2", age=7, parent_ids=["p1"], months_in_home=12, tax_filer_status="non_filer", claimed_as_dependent_by="p1"),
            PersonFact(person_id="c3", age=10, parent_ids=["p1"], months_in_home=12, tax_filer_status="non_filer", claimed_as_dependent_by="p1"),
        ]
        pa_res = ev.evaluate_all(
            pa_3kids,
            DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2027, 2, 15)),
        )
        pa_fed = next(r for r in pa_res.results if r.program == "EITC")
        pa_wptc = next(r for r in pa_res.results if r.program == "State Earned Income Tax Credit")
        self.assertGreater(pa_wptc.annual_amount_cents, 80_500)
        self.assertEqual(pa_wptc.annual_amount_cents, (pa_fed.annual_amount_cents * 1000 + 5000) // 10000)

    def test_04_glossary_v4_bundle_sarif_cli_and_fail_closed_workspaces(self) -> None:
        grepo = load_glossary_v4_repository()
        self.assertEqual(len(grepo.entries), 217)
        self.assertEqual(len(grepo.jurisdictions), 53)
        self.assertEqual(len(grepo.bindings), 320)

        api_g = self.client.get("/api/v1/glossary", params={"jurisdiction": "pa", "limit": 250})
        self.assertEqual(api_g.status_code, 200)
        body = api_g.json()
        self.assertEqual(body["glossary_version"], "4.0.0")
        self.assertEqual(body["bundle_sha256"], GLOSSARY_V4_BUNDLE_SHA256)
        self.assertEqual(body["supported_jurisdictions_count"], 53)
        self.assertEqual(body["total_catalog_entries"], 217)
        # The agency is now the Food and Nutrition Administration (FNA). Its memos keep the
        # name and address their source gives; nothing rewrites them to the old FNS name.
        all_terms = list_glossary_terms(jurisdiction="ALL", limit=250)
        dumped = json.dumps(all_terms)
        self.assertIn("FNA memo", dumped)
        self.assertNotIn("USDA FNS memo", dumped)

        bad_jur = self.client.get("/api/v1/glossary", params={"jurisdiction": "zz_unknown"})
        self.assertEqual(bad_jur.status_code, 422)

        ui_g = self.client.get("/glossary")
        self.assertEqual(ui_g.status_code, 200)
        self.assertIn("Plain-language program glossary", ui_g.text)
        post_g = self.client.post("/api/v1/glossary/search", json={"jurisdiction": "pa", "q": "income", "limit": 10, "offset": 0})
        self.assertEqual(post_g.status_code, 200)

        # Staff and partner workspaces fail closed when OIDC is not configured.
        r_staff = self.client.get("/staff")
        self.assertEqual(r_staff.status_code, 503)
        self.assertIn("Sign-in is not set up here", r_staff.text)
        r_partners = self.client.get("/partners")
        self.assertEqual(r_partners.status_code, 503)
        self.assertIn("Sign-in is not set up here", r_partners.text)

        # CLI lint-notices emits valid SARIF v2.1.0
        with tempfile.TemporaryDirectory() as tmpd:
            sample_notice = Path(tmpd) / "adverse_notice.txt"
            sample_notice.write_text(
                "SNAP Notice of Denial (2026-12-07). Action: Denied. Reason: Monthly gross income "
                "$4,900.00 exceeds the $4,442.00 limit under 7 CFR sec. 273.9. You have 90 days to "
                "request a fair hearing by 2027-03-07 and keep aid pending if appealed within 15 days. "
                "Call 1-800-692-7462 or free legal aid at 1-800-322-7572.",
                encoding="utf-8",
            )
            rc = cli_main(
                ["lint-notices", str(sample_notice), "--format", "sarif", "--jurisdiction", "PA", "--base-dir", tmpd]
            )
            self.assertIn(rc, (0, 1))
            # A notice path outside the named folder is refused before any file is read.
            with self.assertRaises(PermissionError):
                cli_main(["lint-notices", str(sample_notice), "--base-dir", str(Path(tmpd) / "inner")])

    def test_05_ssot_06_perceplog_qc_closed_loop_calibration_and_rls(self) -> None:
        self.assertEqual(len(PROTECTED_RLS_TABLES), 13)
        self.assertIn("calibration_profiles", PROTECTED_RLS_TABLES)
        rls_rep = verify_rls_catalog_coverage_from_sql()
        self.assertTrue(rls_rep.passed, rls_rep.detail)

        lcb = compute_wilson_lcb_bps(errors=18, total=100)
        self.assertGreater(lcb, 900)

        cluster = QCErrorCluster(
            agency_id="pa_dhs",
            jurisdiction_code="pa",
            fns_element_code="FNS-310-311",
            rule_id="SNAP-GROSS-INCOME-311",
            field_name="monthly_wages_cents",
            sample_count=120,
            error_count_over_tolerance=22,
            tolerance_cents=5900,
            window_start=date(2026, 10, 1),
            window_end=date(2026, 12, 7),
        )
        secret = b"test-only-qc-calibration-signing-key"
        att = sign_qc_digest_attestation(
            agency_id="pa_dhs",
            jurisdiction_code="pa",
            window_start=date(2026, 10, 1),
            window_end=date(2026, 12, 7),
            clusters=(cluster,),
            shared_secret=secret,
        )
        pol = verify_and_build_calibration_policy(
            att,
            shared_secret=secret,
            calibration_version="cal-2026-12-07",
            as_of_date=date(2026, 12, 7),
        )
        self.assertEqual(DOC010_HARD_FLOOR_BPS, 4000)
        self.assertGreater(pol.effective_doc011_bps("monthly_wages_cents"), DOC011_BASE_FLOOR_BPS)
        self.assertGreater(
            pol.effective_doc011_bps("monthly_wages_cents", near_cliff_or_tolerance=True),
            pol.effective_doc011_bps("monthly_wages_cents", near_cliff_or_tolerance=False),
        )
        expanded, added = pol.expand_target_fields({"monthly_wages_cents"}, set())
        self.assertIn("pay_frequency", added)
        self.assertIn("ytd_gross_cents", expanded)

        from policy_system.work_a_case.staff_access import StaffPrincipal, require_staff_principal

        # Unauthenticated requests must be rejected (401/403 when OIDC is configured, 503 fail-closed when not)
        resp_unauth = self.client.post(
            "/api/v1/calibration/apply-attestation",
            json=att.model_dump(mode="json"),
        )
        self.assertIn(resp_unauth.status_code, (401, 403, 503))

        # Non-owner staff must be rejected
        self.app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            subject="caseworker-1",
            role="caseworker",
            organization_id="pa_dhs",
            aal_level="AAL2",
        )
        try:
            with patch.dict(
                os.environ,
                {
                    "PLATFORM_OWNER_ORGANIZATION_ID": "pa_dhs",
                    "POLICY_SYSTEM_QC_DIGEST_HMAC_KEY": secret.decode("utf-8"),
                },
                clear=False,
            ):
                resp_non_owner = self.client.post(
                    "/api/v1/calibration/apply-attestation",
                    json=att.model_dump(mode="json"),
                )
                self.assertEqual(resp_non_owner.status_code, 403)

            # Policy owner must still fail closed when signing key is not configured
            self.app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
                subject="owner-1",
                role="owner",
                organization_id="pa_dhs",
                aal_level="AAL2",
            )
            env_without_key = dict(os.environ)
            env_without_key["PLATFORM_OWNER_ORGANIZATION_ID"] = "pa_dhs"
            env_without_key.pop("POLICY_SYSTEM_QC_DIGEST_HMAC_KEY", None)
            with patch.dict(os.environ, env_without_key, clear=True):
                resp_no_key = self.client.post(
                    "/api/v1/calibration/apply-attestation",
                    json=att.model_dump(mode="json"),
                )
                self.assertEqual(resp_no_key.status_code, 503)

            # Policy owner with configured key: tampered HMAC rejected, valid HMAC accepted
            tampered = att.model_copy(update={"hmac_sha256": "0" * 64})
            with patch.dict(
                os.environ,
                {
                    "PLATFORM_OWNER_ORGANIZATION_ID": "pa_dhs",
                    "POLICY_SYSTEM_QC_DIGEST_HMAC_KEY": secret.decode("utf-8"),
                },
                clear=False,
            ):
                resp_bad = self.client.post(
                    "/api/v1/calibration/apply-attestation",
                    json=tampered.model_dump(mode="json"),
                )
                self.assertEqual(resp_bad.status_code, 403)

                resp_ok = self.client.post(
                    "/api/v1/calibration/apply-attestation",
                    json=att.model_dump(mode="json"),
                )
                self.assertEqual(resp_ok.status_code, 200)
        finally:
            self.app.dependency_overrides.pop(require_staff_principal, None)

    def test_06_ssot_07_proof_carrying_ed25519_jcs_oracle_and_mcp_tool(self) -> None:
        jwks_resp = self.client.get("/.well-known/oracle-jwks.json")
        self.assertEqual(jwks_resp.status_code, 200)
        jwks = jwks_resp.json()
        self.assertEqual(jwks["keys"][0]["kty"], "OKP")
        self.assertEqual(jwks["keys"][0]["crv"], "Ed25519")

        req = OracleProveRequest(
            agency_id="pa_dhs",
            jurisdiction_code="phl",
            as_of_date=date(2026, 12, 7),
            household_members=[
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
            ],
            case_facts=DwellingAndCaseFacts(
                jurisdiction="phl",
                as_of_date=date(2026, 12, 7),
                monthly_rent_or_mortgage_cents=120_000,
                has_heating_cooling_or_liheap_gt_20=True,
                is_phl_resident=True,
            ),
            requested_programs=["SNAP", "Medicaid", "EITC"],
            caller_context=OracleCallerContext(locale="es"),
        )
        ora_resp = self.client.post(
            "/api/v1/oracle/prove-and-notice",
            json=req.model_dump(mode="json"),
        )
        self.assertEqual(ora_resp.status_code, 200)
        bundle = ora_resp.json()
        self.assertTrue(verify_proof_carrying_bundle(bundle, jwks))
        self.assertEqual(bundle["statutory_notice"]["glossary_version"], "4.0.0")
        self.assertEqual(bundle["statutory_notice"]["caper_elements_verified"], 7)
        self.assertTrue(bundle["statutory_notice"]["goldberg_v_kelly_compliant"])
        self.assertIsNotNone(bundle["statutory_notice"]["spanish_summary"])
        self.assertTrue(bundle["fti_purged_from_benefit_payload"])

        # SNAP is denied at $4,900/mo for 2-person PA household -> formal UNSAT proof attached
        snap_det = next(d for d in bundle["determinations"] if d["program"] == "SNAP")
        self.assertEqual(snap_det["status"], "INELIGIBLE")
        self.assertIsNotNone(snap_det["formal_proof"])
        self.assertEqual(snap_det["formal_proof"]["solver_status"], "UNSAT")

        # 1-cent tamper invalidates Ed25519 RFC 8785 JCS signature immediately
        tampered_bundle = json.loads(json.dumps(bundle))
        tampered_bundle["determinations"][0]["monthly_amount_cents"] += 1
        self.assertFalse(verify_proof_carrying_bundle(tampered_bundle, jwks))

        # Verify MCP tool `prove_and_notice_eligibility` is registered
        tool_names = ({t.name for t in self.mcp._tool_manager.list_tools()} if hasattr(self.mcp, "_tool_manager") else {t["name"] for t in self.mcp.list_tools_payload()})
        self.assertIn("prove_and_notice_eligibility", tool_names)

    def test_07_ssot_08_statutory_diff_simulator_and_aal3_dual_custody(self) -> None:
        local_repo = SeedSqlMemoryRepository()
        pa_chaps = local_repo.list_chapters(as_of=date(2026, 12, 7), jurisdiction="pa")
        self.assertGreater(len(pa_chaps), 0)

        cand = StagedParameterCandidate(
            agency_id="pa_dhs",
            jurisdiction_code="pa",
            chapter_id=pa_chaps[0].chapter_id,
            param_key="state_eitc_match_bps",
            dimension="default",
            value_int=2500,  # Simulate raising PA WPTC from 10% (1000 bps) to 25% (2500 bps)
            unit="bps",
            effective_from=date(2027, 1, 1),
            effective_to=date(2028, 1, 1),
            citation="72 P.S. sec. 7304 (Simulated TY2027 Amendment)",
            source_quote="Simulated 25% Working Pennsylvanians Tax Credit match rate.",
            source_url="https://www.palegis.us/statutes/unconsolidated/law-information?sessYr=2025&sessInd=0&actNum=45",
            checked_date=date(2026, 12, 7),
        )
        report = run_statutory_diff_simulation(
            local_repo,
            diff_id="sdiff_pa_wptc_25pct",
            agency_id="pa_dhs",
            jurisdiction_code="pa",
            baseline_as_of=date(2027, 1, 15),
            candidate_as_of=date(2027, 1, 15),
            staged_candidates=[cand],
        )
        self.assertEqual(report.formal_invariants.contradictions_detected, 0)
        self.assertEqual(report.formal_invariants.promotion_gate_status, "READY_FOR_AAL3_APPROVAL")
        self.assertGreater(report.household_impact_summary.winners_count, 0)
        self.assertEqual(report.household_impact_summary.losers_count, 0)

        # ACTIVE baseline remains untouched (still 1000 bps) before AAL3 dual-custody promotion
        active_before = local_repo.resolve_parameters("pa", date(2027, 1, 15), [("state_eitc_match_bps", "default")])
        self.assertEqual(active_before[("state_eitc_match_bps", "default")].value_int, 1000)

        # Stage candidate and verify AAL3 dual-custody Separation-of-Duties gate
        local_repo.stage_candidate_parameter("pa_dhs", build_staged_parameter_record(cand, 0))
        aal2_admin = OIDCPrincipal(
            sub="admin-1",
            agency_id="pa_dhs",
            role_code="program_admin",
            aal_level="AAL2",
            amr=["pwd", "totp"],
            irc_authorities=[],
            token_jti="j1",
            iss="https://idp.policy-system.gov",
            aud="tax-benefits-policy-system",
            auth_time=1765120000,
            iat=1765120000,
            exp=1765123600,
            nonce="j1",
        )
        aal3_admin_1 = OIDCPrincipal(
            sub="admin-1",
            agency_id="pa_dhs",
            role_code="program_admin",
            aal_level="AAL3",
            amr=["pwd", "fido2_hw"],
            irc_authorities=[],
            token_jti="j2",
            iss="https://idp.policy-system.gov",
            aud="tax-benefits-policy-system",
            auth_time=1765120000,
            iat=1765120000,
            exp=1765123600,
            nonce="j2",
        )
        aal3_admin_2 = OIDCPrincipal(
            sub="admin-2",
            agency_id="pa_dhs",
            role_code="program_admin",
            aal_level="AAL3",
            amr=["pwd", "fido2_hw"],
            irc_authorities=[],
            token_jti="j3",
            iss="https://idp.policy-system.gov",
            aud="tax-benefits-policy-system",
            auth_time=1765120000,
            iat=1765120000,
            exp=1765123600,
            nonce="j3",
        )
        with self.assertRaises(PermissionError):
            promote_staged_parameters_aal3(
                local_repo,
                agency_id="pa_dhs",
                jurisdiction_code="pa",
                approver_primary=aal2_admin,
                approver_secondary=aal3_admin_2,
            )
        with self.assertRaises(PermissionError):
            promote_staged_parameters_aal3(
                local_repo,
                agency_id="pa_dhs",
                jurisdiction_code="pa",
                approver_primary=aal3_admin_1,
                approver_secondary=aal3_admin_1,
            )
        promoted = promote_staged_parameters_aal3(
            local_repo,
            agency_id="pa_dhs",
            jurisdiction_code="pa",
            approver_primary=aal3_admin_1,
            approver_secondary=aal3_admin_2,
        )
        self.assertEqual(promoted, 1)

    def test_08_fns380_snapqcs_direct_upload_quarantined_by_default(self) -> None:
        members = [
            PersonFact(person_id="p1", age=30, is_primary_applicant=True, monthly_wages_cents=140_000, monthly_unearned_income_cents=0)
        ]
        case = DwellingAndCaseFacts(jurisdiction="pa", as_of_date=date(2026, 11, 15), monthly_rent_or_mortgage_cents=80_000)
        rev = build_qc_case_review_from_evaluations(
            repo=self.repo,
            review_id="rev-quarantine-1",
            review_number="000777",
            sample_month="11/2026",
            case_id=777,
            agency_members=members,
            agency_case=case,
            qc_verified_members=members,
            qc_verified_case=case,
            original_caseworker_sub="wk-1",
            qc_reviewer_sub="qc-1",
        )
        with self.assertRaises(FNS380ScopeBoundaryError):
            serialize_snapqcs_v10_18("pa", 2027, [rev])


if __name__ == "__main__":
    unittest.main()
