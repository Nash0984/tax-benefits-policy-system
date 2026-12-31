from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from datetime import date as _dt_date
from pathlib import Path

from fastapi.encoders import jsonable_encoder

from policy_system import __version__
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.decide_eligibility.kernel import Kernel, KernelUnavailable
from policy_system.decide_eligibility.kernel.pack import write_pack
from policy_system.decide_eligibility.rules.conformance import load_conformance_vectors
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.decide_eligibility.rules.staleness import (
    SourceApiUnavailableError,
    audit_sql_parameter_windows,
    check_regulatory_sources,
)
from policy_system.read_and_change_rules.published_rules_repository import (
    read_approved_source_hosts_from_migration,
)
from policy_system.read_and_change_rules.rules_jawn_figures import (
    RELEASE_LOCK_PATH,
    RULES_JAWN_DIR,
    load_pinned_figures,
    pin_rules_jawn_release,
    read_lock,
)
from policy_system.read_and_change_rules.rules_jawn_latest import sync_rules_jawn_figures
from policy_system.read_and_change_rules.rules_jawn_legal_status import pin_rules_jawn_legal_status
from policy_system.settings import load_settings
from policy_system.stored_records.repository import PolicyRepository, PolicyRepositoryProtocol
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.work_a_case.notices.glossary import lint_notice_files_cli
from policy_system.work_a_case.quality_control.statutory_diff import run_statutory_diff_simulation


def build_repository(
    allow_seed_sql_dev: bool = False,
    allow_single_db_dev: bool = False,
) -> tuple[PolicyRepositoryProtocol, str]:
    """Connects strictly to PostgreSQL via DATABASE_URL unless --seed-sql-dev is passed explicitly."""
    if allow_seed_sql_dev:
        # An explicit --seed-sql-dev wins over DATABASE_URL, as the command line asked for it.
        return (
            SeedSqlMemoryRepository(),
            "Explicit Dev SQL Seed (migrations/002_seed_programs.sql)",
        )
    db_url = os.environ.get("DATABASE_URL", "").strip()
    if db_url:
        fti_url = os.environ.get("FTI_DATABASE_URL", "").strip() or None
        single_db = allow_single_db_dev or os.environ.get("POLICY_SYSTEM_SINGLE_DB_DEV") == "1"
        mode_desc = (
            "PostgreSQL 19 Pool (DATABASE_URL + FTI_DATABASE_URL)"
            if fti_url is not None
            else "PostgreSQL 19 Pool (DATABASE_URL)"
        )
        return (
            PolicyRepository.from_urls(
                db_url,
                fti_url=fti_url,
                allow_single_db_dev=single_db,
            ),
            mode_desc,
        )

    if os.environ.get("POLICY_SYSTEM_ALLOW_SEED_SQL_DEV") == "1":
        return (
            SeedSqlMemoryRepository(),
            "Explicit Dev SQL Seed (migrations/002_seed_programs.sql)",
        )

    raise RuntimeError(
        "DATABASE_URL is not set. Silent static/in-memory fallbacks are disabled. "
        "Provide DATABASE_URL for PostgreSQL or pass --seed-sql-dev explicitly for local testing."
    )


class ServiceLifecycleManager:
    """
    Maintains a worker-level singleton PolicyService and PostgreSQL repository across
    requests, reconnecting transparently if an idle DB socket closes and releasing
    connections cleanly on FastAPI lifespan shutdown.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._repo: PolicyRepositoryProtocol | None = None
        self._service: PolicyService | None = None

    def get_service(self) -> PolicyService:
        if self._service is not None and self._repo is not None:
            return self._service
        with self._lock:
            if self._service is not None and self._repo is not None:
                return self._service
            repo, _ = build_repository()
            svc = PolicyService(repo, settings=load_settings())
            self._repo = repo
            self._service = svc
            return svc

    def close(self) -> None:
        with self._lock:
            if self._service is not None:
                self._service.solver_pool.shutdown()
            if isinstance(self._repo, PolicyRepository):
                self._repo.close()
            self._repo = None
            self._service = None


_default_service_manager = ServiceLifecycleManager()


def create_default_service() -> PolicyService:
    return _default_service_manager.get_service()


def reset_default_service() -> None:
    _default_service_manager.close()


app, mcp_server = create_app_and_mcp(
    create_default_service,
    on_shutdown=_default_service_manager.close,
)


class _ForcedOfflinePort:
    def fetch_ecfr_titles(self) -> dict[str, object]:
        raise SourceApiUnavailableError("Offline mode requested via --offline; live eCFR skipped.")

    def fetch_federal_register_documents(self, doc_numbers: list[str]) -> dict[str, dict[str, object]]:
        raise SourceApiUnavailableError("Offline mode requested via --offline; Federal Register skipped.")


def _pin_rules_jawn(checkout_arg: str) -> int:
    """Write the rules jawn lock from a checkout, against the Navigator's own figures."""
    import subprocess
    from pathlib import Path

    checkout = Path(checkout_arg).resolve()

    def git(*part: str) -> str:
        return subprocess.run(
            ["git", "-C", str(checkout), *part], check=True, capture_output=True, text=True
        ).stdout.strip()

    commit = git("rev-parse", "HEAD")
    commit_time = git("log", "-1", "--format=%cI", "HEAD")
    seed = SeedSqlMemoryRepository(apply_rules_jawn=False)
    rows = [row for row, _, _, _, end in seed.parameters if end is None]
    left_out = pin_rules_jawn_release(
        checkout,
        rows,
        repository="Nash0984/rules-jawn",
        commit=commit,
        commit_time=commit_time,
        approved_hosts=read_approved_source_hosts_from_migration(),
    )
    legal_count = pin_rules_jawn_legal_status(
        checkout,
        repository="Nash0984/rules-jawn",
        commit=commit,
        commit_time=commit_time,
    )
    lock = read_lock()
    lock["pack"] = write_pack(checkout, RULES_JAWN_DIR / "pack.tar.gz")
    RELEASE_LOCK_PATH.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    print(f"Pinned {len(load_pinned_figures())} figures from rules jawn.")
    print(f"Pinned {legal_count} legal status records from rules jawn.")
    for reason in left_out:
        print(f"Left out: {reason}")
    return 0


def _check_kernel() -> int:
    """Print the release the local rules kernel runs, or why it cannot run."""
    kernel = Kernel()
    try:
        print(json.dumps(kernel.release(), indent=2))
    except KernelUnavailable as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        kernel.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="policy-system",
        description=f"Tax and Benefits Policy Navigator v{__version__} & Rules-as-Code Server",
    )
    parser.add_argument("--seed-sql-dev", action="store_true")
    parser.add_argument("--single-db-dev", action="store_true")
    sub = parser.add_subparsers(dest="command")

    serve_cmd = sub.add_parser("serve", help="Start the multi-page FastAPI web UI and REST API")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    serve_cmd.add_argument("--reload", action="store_true")
    serve_cmd.add_argument("--seed-sql-dev", action="store_true", default=argparse.SUPPRESS)
    serve_cmd.add_argument("--single-db-dev", action="store_true", default=argparse.SUPPRESS)

    mcp_cmd = sub.add_parser("mcp", help="Run the MCP server over stdio")
    mcp_cmd.add_argument("--seed-sql-dev", action="store_true", default=argparse.SUPPRESS)
    mcp_cmd.add_argument("--single-db-dev", action="store_true", default=argparse.SUPPRESS)

    info_cmd = sub.add_parser("info", help="Verify loaded jurisdictions, parameters, and conformance vectors")
    info_cmd.add_argument("--seed-sql-dev", action="store_true", default=argparse.SUPPRESS)
    info_cmd.add_argument("--single-db-dev", action="store_true", default=argparse.SUPPRESS)

    win_cmd = sub.add_parser("check-windows", help="Audit SQL parameter effective windows offline")
    win_cmd.add_argument("--as-of", default="2026-12-07")
    win_cmd.add_argument("--warn-days", type=int, default=60)
    win_cmd.add_argument("--fail-on-expired", action="store_true")
    win_cmd.add_argument("--seed-sql-dev", action="store_true", default=argparse.SUPPRESS)
    win_cmd.add_argument("--single-db-dev", action="store_true", default=argparse.SUPPRESS)

    src_cmd = sub.add_parser("check-sources", help="Poll live eCFR + Federal Register APIs and parameter windows")
    src_cmd.add_argument("--as-of", default="2026-12-07")
    src_cmd.add_argument("--warn-days", type=int, default=60)
    src_cmd.add_argument("--offline", action="store_true", help="Force air-gapped offline check (returns exit code 2)")
    src_cmd.add_argument("--seed-sql-dev", action="store_true", default=argparse.SUPPRESS)
    src_cmd.add_argument("--single-db-dev", action="store_true", default=argparse.SUPPRESS)

    lint_cmd = sub.add_parser("lint-notices", help="Lint notice files against Glossary v4.0.0 and 7-element CAPER")
    lint_cmd.add_argument("paths", nargs="+")
    lint_cmd.add_argument("--format", default="sarif", choices=["sarif", "json", "github", "text"])
    lint_cmd.add_argument("--language", default="en", choices=["en", "es"])
    lint_cmd.add_argument("--jurisdiction", default="ALL")
    lint_cmd.add_argument("--as-of", default="2026-12-07")
    lint_cmd.add_argument("--no-caper", action="store_true")
    lint_cmd.add_argument(
        "--base-dir",
        default=None,
        help="Folder the notice paths must stay inside (default: current folder)",
    )

    diff_cmd = sub.add_parser("simulate-diff", help="Run SSOT 08 Statutory Diff and 1-Cent Cliff Simulation")
    diff_cmd.add_argument("--jurisdiction", default="pa")
    diff_cmd.add_argument("--agency-id", default="pa_dhs")
    diff_cmd.add_argument("--baseline", default="2026-12-31")
    diff_cmd.add_argument("--candidate", default="2027-01-15")
    diff_cmd.add_argument("--seed-sql-dev", action="store_true", default=argparse.SUPPRESS)

    sync_cmd = sub.add_parser(
        "db-sync",
        help=(
            "Idempotently apply migrations/001_schema.sql, 002_seed_programs.sql and the "
            "later numbered migrations to PostgreSQL 19"
        ),
    )
    sync_cmd.add_argument("--schema-only", action="store_true", help="Apply 001_schema.sql without 002_seed_programs.sql")
    sync_cmd.add_argument(
        "--pinned",
        action="store_true",
        help="Load the rules jawn figures from the pinned commit instead of the latest release",
    )

    pin_cmd = sub.add_parser(
        "pin-rules-jawn",
        help=(
            "Pin the rules jawn commit checked out in CHECKOUT: write rules-jawn/release-lock.json "
            "and copy the records whose figures the Navigator reads"
        ),
    )
    pin_cmd.add_argument("checkout", help="A rules jawn checkout at the commit to pin")

    sub.add_parser(
        "check-kernel", help="Start the local rules kernel and print the release it runs"
    )

    export_cmd = sub.add_parser(
        "export-cms-tables",
        help="Write the current chapters and figures to exports/cms_policy_chapters.csv and cms_policy_parameters.csv",
    )
    export_cmd.add_argument("--out", default="", help="Folder for the two CSV files (default: the repository's exports/)")

    verification_cmd = sub.add_parser(
        "check-verification-rules",
        help="Read-only PostgreSQL check of the packaged document verification rules (migrations 010 and 011)",
    )
    verification_cmd.add_argument("--as-of", type=_dt_date.fromisoformat, default=today_in())
    verification_cmd.add_argument(
        "--jurisdiction",
        help="Also check query availability for this jurisdiction and its ancestors",
    )

    purge_cmd = sub.add_parser(
        "purge-partner-records",
        help="Count, or with --execute delete, partner records past their retention date",
    )
    purge_cmd.add_argument(
        "--execute", action="store_true",
        help="Delete the records; without it the command only counts them",
    )

    args = parser.parse_args(argv)
    command = args.command or "serve"
    if command == "check-verification-rules":
        from policy_system.check_documents.verification_rule_reconciliation import (
            run_verification_rule_check,
        )

        return run_verification_rule_check(args.as_of, args.jurisdiction)
    use_seed_dev = bool(getattr(args, "seed_sql_dev", False))
    use_single_db = bool(getattr(args, "single_db_dev", False))
    if use_seed_dev:
        os.environ["POLICY_SYSTEM_ALLOW_SEED_SQL_DEV"] = "1"
    if use_single_db:
        os.environ["POLICY_SYSTEM_SINGLE_DB_DEV"] = "1"

    if command == "db-sync":
        from policy_system.settings import REPO_ROOT_DIR

        db_url = os.environ.get("DATABASE_URL", "").strip()
        if not db_url:
            print("ERROR: DATABASE_URL is required for policy-system db-sync.", file=sys.stderr)
            return 1
        fti_url = os.environ.get("FTI_DATABASE_URL", "").strip()
        schema_sql = (REPO_ROOT_DIR / "migrations" / "001_schema.sql").read_text(encoding="utf-8")
        seed_sql = (REPO_ROOT_DIR / "migrations" / "002_seed_programs.sql").read_text(encoding="utf-8")
        # Numbered migrations after 002 run in order on every sync, so each must be idempotent.
        later_migrations = [
            path.read_text(encoding="utf-8")
            for path in sorted((REPO_ROOT_DIR / "migrations").glob("[0-9][0-9][0-9]_*.sql"))
            if int(path.name[:3]) > 2
        ]
        import psycopg

        targets = [("operational", db_url)]
        if fti_url and fti_url != db_url:
            targets.append(("fti", fti_url))
        for label, target_url in targets:
            with psycopg.connect(target_url, autocommit=True) as sync_conn:
                with sync_conn.cursor() as cur:
                    cur.execute(schema_sql)
                    if not getattr(args, "schema_only", False):
                        cur.execute("SELECT COUNT(*) FROM policy_chapters;")
                        row = cur.fetchone()
                        existing_cnt = int(row[0]) if row else 0
                        if existing_cnt == 0:
                            cur.execute(seed_sql)
                    for migration_sql in later_migrations:
                        cur.execute(migration_sql)
                if not getattr(args, "schema_only", False):
                    for line in sync_rules_jawn_figures(
                        sync_conn,
                        read_approved_source_hosts_from_migration(),
                        pinned=bool(getattr(args, "pinned", False)),
                    ):
                        print(f"{label}: {line}")
            print(f"Synchronized PostgreSQL 19 {label} database cleanly.")
        return 0

    if command == "pin-rules-jawn":
        return _pin_rules_jawn(args.checkout)

    if command == "check-kernel":
        return _check_kernel()

    if command == "export-cms-tables":
        from policy_system.read_and_change_rules.cms_table_exports import write_cms_tables
        from policy_system.settings import REPO_ROOT_DIR

        out_dir = Path(args.out) if args.out else REPO_ROOT_DIR / "exports"
        chapters, figures = write_cms_tables(out_dir)
        print(f"Wrote {chapters} chapters and {figures} figures to {out_dir}.")
        return 0

    if command == "purge-partner-records":
        if not os.environ.get("DATABASE_URL", "").strip():
            print("ERROR: Partner records require DATABASE_URL (PostgreSQL).", file=sys.stderr)
            return 1
        repo, _ = build_repository()
        if not isinstance(repo, PolicyRepository):
            print("ERROR: Partner records require PostgreSQL.", file=sys.stderr)
            return 1
        try:
            count = repo.partner_store().purge_due(execute=bool(args.execute))
        finally:
            repo.close()
        action = "Deleted" if args.execute else "Due for deletion (held records excluded)"
        print(f"{action}: {count} partner records")
        return 0

    if command == "lint-notices":
        rc, out_txt = lint_notice_files_cli(
            paths=list(args.paths),
            output_format=str(args.format),
            language=str(args.language),
            jurisdiction_code=str(args.jurisdiction),
            as_of_date=str(args.as_of),
            check_caper=not bool(args.no_caper),
            base_dir=args.base_dir,
        )
        print(out_txt)
        return rc

    if command == "mcp":
        build_repository(allow_seed_sql_dev=use_seed_dev, allow_single_db_dev=use_single_db)
        mcp_server.run()
        return 0

    if command == "check-windows":
        repo, _ = build_repository(allow_seed_sql_dev=use_seed_dev, allow_single_db_dev=use_single_db)
        rep = audit_sql_parameter_windows(
            repo=repo,
            as_of_date=_dt_date.fromisoformat(str(args.as_of)),
            warn_within_days=int(args.warn_days),
        )
        print(json.dumps(jsonable_encoder(rep), indent=2))
        if getattr(args, "fail_on_expired", False) and (rep.expired_count > 0 or rep.expiring_soon_count > 0):
            return 1
        return 0

    if command == "check-sources":
        repo, _ = build_repository(allow_seed_sql_dev=use_seed_dev, allow_single_db_dev=use_single_db)
        port = _ForcedOfflinePort() if getattr(args, "offline", False) else None
        try:
            rep_s = check_regulatory_sources(
                repo=repo,
                as_of_date=_dt_date.fromisoformat(str(args.as_of)),
                warn_within_days=int(args.warn_days),
                http_port=port,
                allow_offline_fallback=False,
            )
        except SourceApiUnavailableError as exc:
            print(str(exc))
            return 2
        print(json.dumps(jsonable_encoder(rep_s), indent=2))
        if rep_s.stale_cfr_count > 0 or rep_s.fr_review_needed_count > 0:
            return 1
        return 0

    if command == "simulate-diff":
        repo, _ = build_repository(allow_seed_sql_dev=use_seed_dev, allow_single_db_dev=use_single_db)
        diff_rep = run_statutory_diff_simulation(
            repo,
            diff_id=f"sdiff_{args.jurisdiction}_{args.candidate}",
            agency_id=str(args.agency_id),
            jurisdiction_code=str(args.jurisdiction),
            baseline_as_of=_dt_date.fromisoformat(str(args.baseline)),
            candidate_as_of=_dt_date.fromisoformat(str(args.candidate)),
        )
        print(json.dumps(jsonable_encoder(diff_rep), indent=2))
        return 0

    if command == "info":
        repo, mode = build_repository(allow_seed_sql_dev=use_seed_dev, allow_single_db_dev=use_single_db)
        settings = load_settings()
        from policy_system.settings import REPO_ROOT_DIR as root
        vectors = load_conformance_vectors(root / "conformance" / "real_world_vectors.yaml")
        phl_chain = repo.jurisdiction_chain("phl")
        print(f"Repository Mode      : {mode}")
        print(f"Loaded Jurisdictions : {len(repo.list_jurisdictions())}")
        print(f"Loaded Parameters    : {len(repo.list_all_parameter_records())}")
        print(f"Default Claude Model : {settings.default_claude_model}")
        print(f"Philadelphia Chain   : {' -> '.join(phl_chain)}")
        print(f"Conformance Vectors  : {len(vectors)} verified statutory vectors ready")
        return 0

    import uvicorn

    _, mode = build_repository(allow_seed_sql_dev=use_seed_dev, allow_single_db_dev=use_single_db)
    print(f"Starting Tax and Benefits Policy Navigator v{__version__} at http://{args.host}:{args.port} [{mode}]")
    uvicorn.run(
        "policy_system.web_app.cli:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
