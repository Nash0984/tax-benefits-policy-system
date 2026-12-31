"""Regression checks for single-pass snapshots, RLS InitPlan, indexes, caching, and web UI."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from isolated_postgres import isolated_postgres

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.read_and_change_rules.current_rows_snapshot import CURRENT_ROWS_FINGERPRINT_SQL
from policy_system.read_and_change_rules.provenance_cache import PROVENANCE_FINGERPRINT_SQL
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.site_pages import STATIC_DIR, TEMPLATES_DIR

REPO_ROOT = Path(__file__).resolve().parents[1]
MIGRATION_052 = REPO_ROOT / "migrations" / "052_rls_initplan_and_missing_indexes.sql"
EXPECTED_INDEXES = (
    "idx_document_submissions_agency_case",
    "idx_document_submissions_agency_owner",
    "idx_document_submissions_review_queue",
    "idx_fti_tax_extractions_agency_case",
    "idx_fti_tax_extractions_agency_owner",
    "idx_document_verdicts_agency_target",
    "idx_document_verdicts_agency_owner",
    "idx_doc_ingestion_jobs_agency_created",
    "idx_doc_ingestion_jobs_agency_owner",
    "idx_doc_ingestion_jobs_agency_case",
    "idx_case_evaluations_agency_case",
    "idx_case_evaluations_agency_owner",
    "idx_hearing_appeals_agency_case",
    "idx_hearing_appeals_agency_appellant",
    "idx_regulatory_staleness_runs_agency_created",
    "idx_calibration_profiles_agency_jur",
    "idx_staff_workspace_sessions_owner_no_org",
    "idx_partner_organizations_partner_id",
)
EXPECTED_INITPLAN_POLICIES = {
    ("calibration_profiles", "cal_profiles_agency_restrictive"),
    ("calibration_profiles", "cal_profiles_agency_select"),
    ("document_submissions", "rls_restrict_agency_doc_submissions"),
    ("document_submissions", "rls_perm_doc_submissions_select"),
    ("document_submissions", "rls_perm_doc_submissions_write"),
    ("document_submissions", "rls_perm_doc_submissions_update"),
    ("fti_tax_extractions", "rls_restrict_fti_agency_and_authority"),
    ("fti_tax_extractions", "rls_perm_fti_select"),
    ("fti_tax_extractions", "rls_perm_fti_write"),
    ("fti_tax_extractions", "rls_perm_fti_update"),
    ("document_verdicts", "rls_restrict_agency_verdicts"),
    ("document_verdicts", "rls_perm_verdicts_all"),
    ("document_ingestion_jobs", "rls_restrict_agency_jobs"),
    ("document_ingestion_jobs", "rls_perm_jobs_all"),
    ("intake_sessions", "rls_restrict_agency_intake_sessions"),
    ("intake_sessions", "rls_perm_intake_sessions_all"),
    ("case_evaluations", "rls_restrict_agency_evals"),
    ("case_evaluations", "rls_perm_evals_all"),
    ("hearing_appeals", "rls_restrict_agency_appeals"),
    ("hearing_appeals", "rls_perm_appeals_all"),
    ("audit_events", "rls_restrict_agency_audit"),
    ("user_program_scopes", "rls_restrict_agency_scopes"),
    ("user_program_scopes", "rls_perm_scopes_select"),
    ("qc_case_reviews", "pol_qc_case_reviews_agency_restrictive"),
    ("regulatory_staleness_runs", "pol_regulatory_staleness_runs_restrictive"),
    ("agency_submissions", "rls_restrict_agency_submissions"),
    ("agency_submissions", "rls_perm_agency_submissions_all"),
    ("resident_upload_invitations", "resident_upload_invitations_access"),
    ("partner_organizations", "partner_organizations_own"),
    ("partner_certifications", "partner_certifications_own"),
    ("staff_workspace_sessions", "staff_workspace_sessions_own"),
}


def test_fingerprint_queries_scan_policy_tables_once() -> None:
    for sql in (CURRENT_ROWS_FINGERPRINT_SQL, PROVENANCE_FINGERPRINT_SQL):
        normalized = " ".join(sql.split())
        assert normalized.startswith("SELECT (")
        assert normalized.count("FROM parameters") == 1
        assert normalized.count("FROM policy_chapters") == 1
    assert CURRENT_ROWS_FINGERPRINT_SQL.count("FROM jurisdictions") == 1


def test_migration_052_initplan_indexes_and_agency_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from policy_system.web_app.cli import main

    with isolated_postgres(
        "rls-perf-hardening-",
        "PostgreSQL server tools are required for RLS and index checks.",
        port=55477,
    ) as conn:
        monkeypatch.setenv("DATABASE_URL", conn.info.dsn)
        monkeypatch.delenv("FTI_DATABASE_URL", raising=False)
        monkeypatch.delenv("POLICY_SYSTEM_DATABASE_URL", raising=False)

        assert main(["db-sync", "--pinned"]) == 0
        # Running migration 052 a second time must be a safe no-op.
        conn.execute(MIGRATION_052.read_text(encoding="utf-8"), prepare=False)

        rows = conn.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public';"
        ).fetchall()
        found_indexes = {row[0] for row in rows}
        for index_name in EXPECTED_INDEXES:
            assert index_name in found_indexes, index_name

        policy_rows = conn.execute(
            """
            SELECT tablename, policyname, coalesce(qual, ''), coalesce(with_check, '')
            FROM pg_policies
            WHERE schemaname = 'public';
            """
        ).fetchall()
        policy_map = {
            (row[0], row[1]): (row[2], row[3]) for row in policy_rows
        }
        initplan_rx = re.compile(r"\(\s*SELECT\b[^)]*current_setting\(", re.IGNORECASE)
        for key in EXPECTED_INITPLAN_POLICIES:
            assert key in policy_map, key
            qual, with_check = policy_map[key]
            combined = f"{qual} {with_check}"
            assert initplan_rx.search(combined), (key, combined)

        # Seed rows across two agencies as table owner.
        digest = "a" * 64
        token_a = "b" * 64
        email_a = "c" * 64
        inv_a = str(uuid.uuid4())
        inv_b = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO document_submissions (
                submission_id, agency_id, owner_sub, case_id, person_id,
                jurisdiction_code, document_type, proof_type, sha256_digest,
                mime_type, extraction_mode, confidence_bps
            ) VALUES
                ('doc-rls-a', 'agency-a', 'user-a', 'case-a', 'p1', 'pa', 'pay_stub', 'earned_income', %s, 'application/pdf', 'pre_classified', 9500),
                ('doc-rls-b', 'agency-b', 'user-b', 'case-b', 'p1', 'pa', 'pay_stub', 'earned_income', %s, 'application/pdf', 'pre_classified', 9500);
            """,
            (digest, digest),
        )
        conn.execute(
            """
            INSERT INTO intake_sessions (
                session_id, agency_id, owner_sub, jurisdiction_code, as_of_date, session_state_json
            ) VALUES
                ('sess-rls-a', 'agency-a', 'user-a', 'pa', '2026-12-01', '{}'::jsonb),
                ('sess-rls-b', 'agency-b', 'user-b', 'pa', '2026-12-01', '{}'::jsonb);
            """
        )
        conn.execute(
            """
            INSERT INTO partner_organizations (
                agency_org_id, partner_org_id, display_name, jurisdiction, retention_months, retention_basis
            ) VALUES
                ('agency-a', 'partner-a', 'Partner A', 'pa', 36, 'test'),
                ('agency-b', 'partner-b', 'Partner B', 'pa', 36, 'test');
            """
        )
        conn.execute(
            """
            INSERT INTO staff_workspace_sessions (
                workspace_key, session_id, organization_id, owner_subject
            ) VALUES
                ('ws-a', 'ws-sess-a', 'agency-a', 'staff-a'),
                ('ws-b', 'ws-sess-b', 'agency-b', 'staff-b');
            """
        )
        conn.execute(
            """
            INSERT INTO resident_upload_invitations (
                invitation_id, token_sha256, recipient_email_hmac, agency_id,
                created_by_subject, expires_at
            ) VALUES
                (%s::uuid, %s, %s, 'agency-a', 'sup-a', now() + interval '1 day'),
                (%s::uuid, %s, %s, 'agency-b', 'sup-b', now() + interval '1 day');
            """,
            (inv_a, token_a, email_a, inv_b, "d" * 64, "e" * 64),
        )
        conn.execute(
            """
            INSERT INTO document_ingestion_jobs (
                agency_id, case_id, person_id, owner_sub, jurisdiction_code,
                document_type, storage_bucket, storage_object_key, expected_mime_type,
                expected_sha256, kms_key_arn, worm_retain_until, status
            ) VALUES
                ('agency-a', 'case-a', 'p1', 'user-a', 'pa', 'pay_stub', 'bucket-a', 'key-rls-a', 'application/pdf', %s, 'kms-a', now() + interval '30 days', 'QUEUED'),
                ('agency-b', 'case-b', 'p1', 'user-b', 'pa', 'pay_stub', 'bucket-b', 'key-rls-b', 'application/pdf', %s, 'kms-b', now() + interval '30 days', 'QUEUED');
            """,
            (digest, digest),
        )

        with conn.transaction():
            conn.execute("SET LOCAL ROLE policy_app_runtime;")
            conn.execute("SELECT set_config('app.agency_id', 'agency-a', true);")
            conn.execute("SELECT set_config('app.role_code', 'caseworker', true);")
            conn.execute("SELECT set_config('app.aal_level', 'AAL2', true);")
            conn.execute("SELECT set_config('app.principal_sub', 'user-a', true);")

            assert [
                r[0] for r in conn.execute("SELECT submission_id FROM document_submissions;").fetchall()
            ] == ["doc-rls-a"]
            assert [
                r[0] for r in conn.execute("SELECT session_id FROM intake_sessions;").fetchall()
            ] == ["sess-rls-a"]
            assert [
                r[0] for r in conn.execute("SELECT partner_org_id FROM partner_organizations;").fetchall()
            ] == ["partner-a"]
            assert [
                r[0] for r in conn.execute("SELECT workspace_key FROM staff_workspace_sessions;").fetchall()
            ] == ["ws-a"]
            assert conn.execute("SELECT invitation_id FROM resident_upload_invitations;").fetchall() == []
            assert [
                r[0] for r in conn.execute("SELECT storage_object_key FROM document_ingestion_jobs;").fetchall()
            ] == ["key-rls-a"]

            # Migration 020 preserved: platform_admin at AAL2 can inspect jobs across agencies.
            conn.execute("SELECT set_config('app.role_code', 'platform_admin', true);")
            assert sorted(
                r[0] for r in conn.execute("SELECT storage_object_key FROM document_ingestion_jobs;").fetchall()
            ) == ["key-rls-a", "key-rls-b"]

            # Applicant can match only their active invitation token + email HMAC.
            conn.execute("SELECT set_config('app.role_code', 'applicant', true);")
            conn.execute("SELECT set_config('app.invitation_token_sha256', %s, true);", (token_a,))
            conn.execute("SELECT set_config('app.invitation_email_hmac', %s, true);", (email_a,))
            assert [
                str(r[0]) for r in conn.execute("SELECT invitation_id FROM resident_upload_invitations;").fetchall()
            ] == [inv_a]


def test_static_assets_emit_etag_and_revalidate_304() -> None:
    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    client = TestClient(app)

    asset = client.get("/static/common.js")
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=3600, must-revalidate"
    etag = asset.headers["etag"]
    assert etag.startswith('"') and etag.endswith('"')

    not_modified = client.get("/static/common.js", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.headers["etag"] == etag

    weak_match = client.get("/static/common.js", headers={"If-None-Match": f"W/{etag}"})
    assert weak_match.status_code == 304

    vendored = client.get("/static/uswds/js/uswds-init.min.js")
    assert vendored.status_code == 200
    assert vendored.headers["cache-control"] == "public, max-age=86400"
    assert vendored.headers.get("etag")


def test_accessibility_contrast_roster_headers_and_meta_descriptions() -> None:
    css = (STATIC_DIR / "workspace-pages.css").read_text(encoding="utf-8")
    assert "#00a91c" not in css
    assert ".badge.ok { background: #216e1f; color: #ffffff; }" in css

    screener_tpl = (TEMPLATES_DIR / "screener.html").read_text(encoding="utf-8")
    assert "<th></th>" not in screener_tpl
    assert '<th scope="col"><span class="usa-sr-only">Actions</span></th>' in screener_tpl

    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    client = TestClient(app)
    for path in (
        "/",
        "/screener",
        "/chat",
        "/cliffs",
        "/navigator",
        "/documents",
        "/notices",
        "/rule-map",
        "/tax-consent",
        "/sign-in",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert '<meta name="description"' in resp.text, path

    assert client.get("/review-queue").status_code == 503
    for template_name in (
        "review_queue.html",
        "workspace_unavailable.html",
        "staff.html",
        "partners.html",
        "studio.html",
    ):
        template_text = (TEMPLATES_DIR / template_name).read_text(encoding="utf-8")
        assert '<meta name="description"' in template_text, template_name


def test_screener_cls_mitigations_font_preload_fallback_and_ssr_roster() -> None:
    layout = (TEMPLATES_DIR / "layout.html").read_text(encoding="utf-8")
    for font_file in (
        "sourcesanspro-regular-webfont.woff2",
        "sourcesanspro-bold-webfont.woff2",
    ):
        expected = (
            f'<link rel="preload" href="/static/uswds/fonts/source-sans-pro/{font_file}" '
            'as="font" type="font/woff2" crossorigin />'
        )
        assert expected in layout

    project_css = (STATIC_DIR / "project.css").read_text(encoding="utf-8")
    assert 'font-family: "Source Sans Pro Fallback";' in project_css
    assert "size-adjust:" in project_css
    assert "--font-sans:" in project_css and '"Source Sans Pro Fallback"' in project_css

    workspace_css = (STATIC_DIR / "workspace-pages.css").read_text(encoding="utf-8")
    assert ".context-chain { margin: 0.75rem 0 0.5rem; max-width: none; }" in workspace_css

    service = PolicyService(SeedSqlMemoryRepository())
    app, _ = create_app_and_mcp(lambda: service)
    client = TestClient(app)
    resp = client.get("/screener")
    assert resp.status_code == 200
    assert '<tbody id="roster-tbody">' in resp.text
    tbody = resp.text.split('<tbody id="roster-tbody">', 1)[1].split("</tbody>", 1)[0]
    assert '<tr data-idx="0">' in tbody
    assert 'data-f="person_id"' in tbody
    assert 'data-remove="0"' in tbody


def test_migration_053_parameter_resolution_indexes_and_sql_equivalence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, date, datetime, timedelta

    from policy_system.stored_records.repository import PolicyRepository
    from policy_system.web_app.cli import main

    with isolated_postgres(
        "param-res-perf-",
        "PostgreSQL server tools are required for parameter index checks.",
        port=55479,
    ) as conn:
        monkeypatch.setenv("DATABASE_URL", conn.info.dsn)
        monkeypatch.delenv("FTI_DATABASE_URL", raising=False)
        monkeypatch.delenv("POLICY_SYSTEM_DATABASE_URL", raising=False)

        assert main(["db-sync", "--pinned"]) == 0
        # Migration 053 must be repeatable on every deploy.
        migration_053 = (REPO_ROOT / "migrations" / "053_parameter_resolution_indexes.sql").read_text(
            encoding="utf-8"
        )
        conn.execute(migration_053, prepare=False)
        conn.execute("VACUUM ANALYZE policy_chapters, parameters;")

        rows = conn.execute(
            """
            SELECT i.relname, ix.indisvalid
            FROM pg_index ix
            JOIN pg_class i ON i.oid = ix.indexrelid
            WHERE i.relname = ANY(%s)
            ORDER BY i.relname;
            """,
            (["idx_parameters_key_dim_jur", "idx_policy_chapters_id_recorded"],),
        ).fetchall()
        assert rows == [
            ("idx_parameters_key_dim_jur", True),
            ("idx_policy_chapters_id_recorded", True),
        ]

        as_of = date(2026, 11, 15)
        now_ts = datetime.now(UTC)
        plan = "\n".join(
            r[0]
            for r in conn.execute(
                """
                EXPLAIN (ANALYZE, BUFFERS)
                SELECT DISTINCT ON (p.param_key, p.dimension) p.param_id
                FROM parameters p
                JOIN policy_chapters c ON c.chapter_id = p.chapter_id
                WHERE p.jurisdiction_code = ANY(%s::text[])
                  AND p.effective_period @> %s::date
                  AND p.recorded_period @> %s::timestamptz
                  AND c.recorded_period @> %s::timestamptz
                ORDER BY p.param_key ASC, p.dimension ASC, array_position(%s::text[], p.jurisdiction_code) ASC;
                """,
                (["phl", "pa", "us"], as_of, now_ts, now_ts, ["phl", "pa", "us"]),
            ).fetchall()
        )
        assert "Index Only Scan using idx_policy_chapters_id_recorded" in plan

        repo = PolicyRepository.from_urls(conn.info.dsn, allow_single_db_dev=True)
        try:
            snapshot = repo._current_rows.get(repo._checkout)
            just_before = snapshot.loaded_at - timedelta(microseconds=1)
            # Single-key, multi-key, and cross-product pairs (k1, d1), (k2, d2)
            # where (k1, d2) and (k2, d1) may also exist in parameters.
            pair_sets = [
                [("fpl_100_monthly_cents", "hh_size:3")],
                [("aca_age_curve_factor_millis", "age:0_14")],
                [
                    ("fed_tax_bracket_rate_bps", "b1"),
                    ("fed_tax_bracket_upper_cents", "hoh:b1"),
                    ("eitc_max_credit_cents", "children:2"),
                    ("eitc_completed_phaseout_cents", "mfj:children:0"),
                ],
            ]
            for pairs in pair_sets:
                mem_res = dict(repo.resolve_parameters("phl", as_of, pairs))
                db_res = dict(repo.resolve_parameters("phl", as_of, pairs, as_of_recorded=just_before))
                assert mem_res == db_res
                assert set(mem_res).issubset(set(pairs))

            # Inside parameter_snapshot_cache(recorded_ts=None), a live read must stay
            # pinned to CurrentRows even if snapshot.loaded_at is ahead of the scope's clock.
            with repo.parameter_snapshot_cache(recorded_ts=None):
                pinned = repo._current()
                assert pinned is snapshot
                assert dict(repo.resolve_parameters("phl", as_of, pair_sets[0])) == dict(
                    repo.resolve_parameters("phl", as_of, pair_sets[0], as_of_recorded=None)
                )
        finally:
            repo.close()


