from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date
from pathlib import Path

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.conformance import load_conformance_vectors
from policy_system.repository import PolicyRepository, PolicyRepositoryProtocol
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import load_settings
from policy_system.staleness import audit_parameter_windows, check_regulatory_sources


def build_repository(allow_seed_sql_dev: bool = False) -> tuple[PolicyRepositoryProtocol, str]:
    """
    Connects strictly to PostgreSQL via POLICY_SYSTEM_DATABASE_URL or DATABASE_URL.
    Refuses to fall back silently to in-memory seed data unless `--seed-sql-dev`
    (or `POLICY_SYSTEM_ALLOW_SEED_SQL_DEV=1`) is explicitly passed by the operator.
    """
    custom_db_url = os.environ.get("POLICY_SYSTEM_DATABASE_URL", "").strip()
    standard_db_url = os.environ.get("DATABASE_URL", "").strip()
    db_url = custom_db_url or standard_db_url
    if db_url:
        import psycopg

        conn = psycopg.connect(db_url, autocommit=True)
        source = "POLICY_SYSTEM_DATABASE_URL" if custom_db_url else "DATABASE_URL"
        return PolicyRepository(conn), f"PostgreSQL ({source})"

    explicit_dev = allow_seed_sql_dev or os.environ.get("POLICY_SYSTEM_ALLOW_SEED_SQL_DEV") == "1"
    if explicit_dev:
        return (
            SeedSqlMemoryRepository(),
            "Explicit Dev SQL Seed (src/policy_system/migrations/002_seed_programs.sql)",
        )

    raise RuntimeError(
        "POLICY_SYSTEM_DATABASE_URL and DATABASE_URL are not set. "
        "Silent static/in-memory fallbacks are disabled. Provide either connection variable "
        "or pass --seed-sql-dev explicitly."
    )


def create_default_service() -> PolicyService:
    repo, _ = build_repository()
    return PolicyService(
        repo,
        settings=load_settings(),
        partner_store=repo.partner_store() if isinstance(repo, PolicyRepository) else None,
    )


class _RedactAuthQueryFilter(logging.Filter):
    """Drop the query string from access-log lines for /auth/ paths.

    OAuth callbacks carry authorization codes in the query string. Redacting only those
    lines keeps the rest of the access log, and applies however Uvicorn is started.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            if separator and path.startswith("/auth/"):
                record.args = (*args[:2], path + "?[redacted]", *args[3:])
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactAuthQueryFilter())

app, mcp_server = create_app_and_mcp(create_default_service)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="policy-system",
        description="Tax and Benefits Policy Navigator & Multi-Program Rules-as-Code Server",
    )
    parser.add_argument(
        "--seed-sql-dev",
        action="store_true",
        help="Run against the packaged 002_seed_programs.sql without PostgreSQL",
    )
    sub = parser.add_subparsers(dest="command")

    serve_cmd = sub.add_parser("serve", help="Start the multi-page FastAPI web UI and REST API")
    serve_cmd.add_argument(
        "--host",
        default=os.environ.get("HOST", "127.0.0.1"),
        help="Bind host (default: $HOST, else 127.0.0.1)",
    )
    serve_cmd.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8000")),
        help="Bind port (default: $PORT, else 8000)",
    )
    serve_cmd.add_argument("--reload", action="store_true", help="Enable auto-reload")
    serve_cmd.add_argument(
        "--seed-sql-dev",
        action="store_true",
        help="Explicitly allow SQL seed dev repository",
    )

    mcp_cmd = sub.add_parser("mcp", help="Run the MCP server over stdio for Claude Desktop / IDEs")
    mcp_cmd.add_argument(
        "--seed-sql-dev",
        action="store_true",
        help="Explicitly allow SQL seed dev repository",
    )

    info_cmd = sub.add_parser(
        "info", help="Verify loaded chapters, quote-attested parameters, and conformance vectors"
    )
    info_cmd.add_argument(
        "--seed-sql-dev",
        action="store_true",
        help="Explicitly allow SQL seed dev repository",
    )

    for name, description in (
        ("check-windows", "Inspect every stored parameter's effective-date window"),
        ("check-sources", "Check official federal APIs for advisory source-change signals"),
    ):
        monitor_cmd = sub.add_parser(name, help=description)
        monitor_cmd.add_argument("--seed-sql-dev", action="store_true")
        monitor_cmd.add_argument("--as-of", type=date.fromisoformat, default=date.today())
        monitor_cmd.add_argument("--warn-days", type=int, default=60, choices=range(0, 3661),
                                 metavar="0..3660")
        if name == "check-sources":
            monitor_cmd.add_argument(
                "--offline", action="store_true", help="Do not contact official APIs"
            )

    purge_cmd = sub.add_parser(
        "purge-partner-records",
        help="Preview expired, unheld partner records eligible for deletion",
    )
    purge_cmd.add_argument(
        "--execute", action="store_true", help="Permanently delete the due, unheld records"
    )

    verification_cmd = sub.add_parser(
        "check-verification-rules",
        help="Read-only PostgreSQL coverage check against packaged verification rules 006–009",
    )
    verification_cmd.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    verification_cmd.add_argument(
        "--jurisdiction",
        help="Also check query availability for this jurisdiction and its ancestors",
    )

    args = parser.parse_args(argv)
    command = args.command or "serve"
    if command == "check-verification-rules":
        from policy_system.verification_rule_reconciliation import run_verification_rule_check

        return run_verification_rule_check(args.as_of, args.jurisdiction)

    use_seed_dev = bool(getattr(args, "seed_sql_dev", False))
    if use_seed_dev:
        os.environ["POLICY_SYSTEM_ALLOW_SEED_SQL_DEV"] = "1"

    if command == "purge-partner-records":
        repo, _ = build_repository()
        if not isinstance(repo, PolicyRepository):
            raise RuntimeError("Partner records require the configured PostgreSQL database.")
        count = repo.partner_store().purge_due(execute=args.execute)
        action = "Deleted" if args.execute else "Eligible for deletion"
        print(f"{action}: {count} partner records")
        return 0

    if command in {"check-windows", "check-sources"}:
        repo, _ = build_repository(allow_seed_sql_dev=use_seed_dev)
        if command == "check-windows":
            report = audit_parameter_windows(repo, args.as_of, args.warn_days)
            print(report.model_dump_json(indent=2))
            return 1 if any(
                report.counts.get(status, 0) for status in ("EXPIRED_NO_SUCCESSOR", "UNVERIFIED")
            ) else 0
        sources = check_regulatory_sources(
            repo, args.as_of, args.warn_days, live=not args.offline
        )
        print(sources.model_dump_json(indent=2))
        if sources.live_api_status != "COMPLETE":
            return 2
        return 1 if any(f.status == "REVIEW_REQUIRED" for f in sources.findings) else 0

    if command == "mcp":
        build_repository(allow_seed_sql_dev=use_seed_dev)
        mcp_server.run()
        return 0

    if command == "info":
        repo, mode = build_repository(allow_seed_sql_dev=use_seed_dev)
        settings = load_settings()
        root = Path(__file__).resolve().parents[2]
        vectors = load_conformance_vectors(root / "conformance" / "real_world_vectors.yaml")
        phl_chain = repo.jurisdiction_chain("phl")
        print(f"Repository Mode      : {mode}")
        print(f"Default Claude Model : {settings.default_claude_model}")
        print("Rule changes         : authenticated Owner only")
        print(f"Audit logging        : {'on' if settings.audit_logging_enabled else 'off'}")
        print(f"Philadelphia Chain   : {' -> '.join(phl_chain)}")
        print(f"Conformance Vectors  : {len(vectors)} verified statutory vectors ready")
        return 0

    import uvicorn

    _, mode = build_repository(allow_seed_sql_dev=use_seed_dev)
    settings = load_settings()
    edits = "Owner-only policy publishing"
    audit = "audit logging on" if settings.audit_logging_enabled else "audit logging off"
    print(
        f"Starting Tax and Benefits Policy Navigator UI & API at http://{args.host}:{args.port} "
        f"[{mode}; {edits}; {audit}]"
    )
    uvicorn.run(
        "policy_system.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
