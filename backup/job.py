from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit


class BackupConfigurationError(ValueError):
    """The backup service is missing or has invalid configuration."""


class BackupExecutionError(RuntimeError):
    """A backup tool failed without exposing its captured output."""


@dataclass(frozen=True)
class DatabaseSource:
    label: str
    connection_uri: str
    pgpass_entry: str


@dataclass(frozen=True)
class BackupConfig:
    sources: tuple[DatabaseSource, ...]
    r2_endpoint_url: str
    r2_bucket: str
    r2_access_key_id: str
    r2_secret_access_key: str
    age_recipient: str
    prefix: str
    timeout_seconds: int


def _escape_pgpass_field(value: str) -> str:
    if any(char in value for char in ("\x00", "\n", "\r")):
        raise BackupConfigurationError("Database connection details contain an invalid control character.")
    return value.replace("\\", "\\\\").replace(":", "\\:")


def _base_tool_environment() -> dict[str, str]:
    allowed = {
        "HOME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "PATH",
        "SSL_CERT_DIR",
        "SSL_CERT_FILE",
        "TEMP",
        "TMP",
        "TMPDIR",
        "TZ",
    }
    return {name: value for name, value in os.environ.items() if name in allowed}


def parse_database_url(label: str, database_url: str) -> tuple[DatabaseSource, tuple[str, int, str]]:
    """Build a password-free libpq URI and a private pgpass row from a DATABASE_URL."""
    try:
        parsed = urlsplit(database_url)
        if parsed.scheme not in {"postgres", "postgresql"}:
            raise BackupConfigurationError(f"{label} database URL must use PostgreSQL.")
        if (
            not parsed.hostname
            or not parsed.username
            or not parsed.path.startswith("/")
            or parsed.path.startswith("//")
            or "/" in parsed.path[1:]
            or not parsed.path.strip("/")
            or parsed.fragment
        ):
            raise BackupConfigurationError(f"{label} database URL must include host, user, and database.")
        if "," in parsed.hostname:
            raise BackupConfigurationError(f"{label} database URL must identify exactly one host.")
        port = parsed.port or 5432
        username = unquote(parsed.username)
        password = unquote(parsed.password or "")
        database_name = unquote(parsed.path.lstrip("/"))
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, BackupConfigurationError):
            raise
        raise BackupConfigurationError(f"{label} database URL is invalid.") from None

    if not database_name or "/" in database_name:
        raise BackupConfigurationError(f"{label} database URL must identify exactly one database.")

    allowed_query = {
        "application_name",
        "channel_binding",
        "connect_timeout",
        "sslcert",
        "sslkey",
        "sslmode",
        "sslrootcert",
        "target_session_attrs",
    }
    try:
        query_items = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise BackupConfigurationError(f"{label} database URL has an invalid query string.") from None
    if any(key not in allowed_query for key, _ in query_items):
        raise BackupConfigurationError(
            f"{label} database URL has unsupported query settings; use standard libpq TLS settings only."
        )
    for key, value in query_items:
        if any(char in value for char in ("\x00", "\n", "\r")):
            raise BackupConfigurationError(f"{label} database URL contains an invalid connection setting.")
        if key == "sslmode" and value not in {
            "disable",
            "allow",
            "prefer",
            "require",
            "verify-ca",
            "verify-full",
        }:
            raise BackupConfigurationError(f"{label} database URL has an invalid SSL mode.")

    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{quote(username, safe='')}@{host}:{port}"
    safe_uri = urlunsplit(
        (
            "postgresql",
            netloc,
            f"/{quote(database_name, safe='')}",
            urlencode(query_items),
            "",
        )
    )
    pgpass = ":".join(
        _escape_pgpass_field(field)
        for field in (parsed.hostname, str(port), database_name, username, password)
    )
    return DatabaseSource(label=label, connection_uri=safe_uri, pgpass_entry=pgpass), (
        parsed.hostname,
        port,
        database_name,
    )


def _validate_endpoint(endpoint: str) -> str:
    try:
        parsed = urlsplit(endpoint)
        port = parsed.port
    except ValueError:
        raise BackupConfigurationError("R2_ENDPOINT_URL is invalid.") from None
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or port is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or not parsed.hostname
        or not re.fullmatch(r"[0-9a-f]{32}\.us\.r2\.cloudflarestorage\.com", parsed.hostname)
    ):
        raise BackupConfigurationError(
            "R2_ENDPOINT_URL must be the HTTPS US-jurisdiction endpoint for this Cloudflare account."
        )
    return f"https://{parsed.hostname}"


def _required(env: dict[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise BackupConfigurationError(f"{name} is required.")
    return value


def load_config(env: dict[str, str] | None = None) -> BackupConfig:
    values = dict(os.environ if env is None else env)
    raw_sources: list[tuple[str, str]] = [
        ("operational", _required(values, "DATABASE_URL")),
    ]
    fti_url = values.get("FTI_DATABASE_URL", "").strip()
    if fti_url:
        raw_sources.append(("fti", fti_url))

    sources: list[DatabaseSource] = []
    seen: set[tuple[str, int, str]] = set()
    for label, raw_url in raw_sources:
        source, identity = parse_database_url(label, raw_url)
        if identity not in seen:
            sources.append(source)
            seen.add(identity)

    endpoint = _validate_endpoint(_required(values, "R2_ENDPOINT_URL"))
    bucket = _required(values, "R2_BUCKET")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
        raise BackupConfigurationError("R2_BUCKET must be a lowercase DNS-compatible bucket name.")

    recipient = _required(values, "BACKUP_AGE_RECIPIENT")
    if not re.fullmatch(r"age1[0-9a-z]{58}", recipient):
        raise BackupConfigurationError("BACKUP_AGE_RECIPIENT must be an age X25519 public recipient.")

    prefix = _required(values, "BACKUP_PREFIX")
    parts = prefix.split("/")
    if (
        not prefix
        or prefix.startswith("/")
        or prefix.endswith("/")
        or len(prefix) > 200
        or any(part in {"", ".", ".."} for part in parts)
        or not all(re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", part) for part in parts)
    ):
        raise BackupConfigurationError("BACKUP_PREFIX must contain safe lowercase object-key segments.")

    access_key_id = _required(values, "R2_ACCESS_KEY_ID")
    secret_access_key = _required(values, "R2_SECRET_ACCESS_KEY")
    try:
        timeout_seconds = int(values.get("BACKUP_TIMEOUT_SECONDS", "14400"))
    except ValueError:
        raise BackupConfigurationError("BACKUP_TIMEOUT_SECONDS must be an integer.") from None
    if not 300 <= timeout_seconds <= 86400:
        raise BackupConfigurationError("BACKUP_TIMEOUT_SECONDS must be between 300 and 86400.")

    return BackupConfig(
        sources=tuple(sources),
        r2_endpoint_url=endpoint,
        r2_bucket=bucket,
        r2_access_key_id=access_key_id,
        r2_secret_access_key=secret_access_key,
        age_recipient=recipient,
        prefix=prefix,
        timeout_seconds=timeout_seconds,
    )


def _log(event: str, **fields: object) -> None:
    print(
        json.dumps(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "event": event,
                **fields,
            },
            separators=(",", ":"),
            sort_keys=True,
        ),
        flush=True,
    )


def _pg_dump_command(source: DatabaseSource) -> list[str]:
    return [
        "pg_dump",
        "--no-password",
        "--no-owner",
        "--no-acl",
        "--format=custom",
        "--compress=6",
        "--dbname",
        source.connection_uri,
    ]


def _aws_environment(config: BackupConfig) -> dict[str, str]:
    env = _base_tool_environment()
    env.update(
        {
            "AWS_ACCESS_KEY_ID": config.r2_access_key_id,
            "AWS_SECRET_ACCESS_KEY": config.r2_secret_access_key,
            "AWS_DEFAULT_REGION": "auto",
            "AWS_EC2_METADATA_DISABLED": "true",
        }
    )
    return env


def _object_key(config: BackupConfig, label: str, now: datetime | None = None) -> str:
    instant = now or datetime.now(UTC)
    if instant.tzinfo is None:
        raise ValueError("Backup timestamps must include a timezone.")
    instant = instant.astimezone(UTC)
    suffix = uuid.uuid4().hex[:12]
    return (
        f"{config.prefix}/{label}/{instant:%Y/%m/%d}/"
        f"{instant:%H%M%S}-{suffix}.dump.age"
    )


def _run_pipeline(
    source: DatabaseSource,
    config: BackupConfig,
    temp_dir: Path,
    *,
    popen: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
    run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
) -> str:
    pgpass_path = temp_dir / "pgpass"
    encrypted_path = temp_dir / f"{source.label}.dump.age"
    try:
        descriptor = os.open(pgpass_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as pgpass_file:
            pgpass_file.write(source.pgpass_entry + "\n")
        encrypted_path.touch(mode=0o600, exist_ok=False)
    except OSError as exc:
        pgpass_path.unlink(missing_ok=True)
        raise BackupExecutionError(
            f"{source.label} temporary credentials or encrypted output could not be prepared "
            f"({type(exc).__name__})."
        ) from None

    pg_env = _base_tool_environment()
    for name in ("PGSSLCERT", "PGSSLCRL", "PGSSLCRLDIR", "PGSSLKEY", "PGSSLROOTCERT"):
        if value := os.environ.get(name):
            pg_env[name] = value
    pg_env["PGPASSFILE"] = str(pgpass_path)

    key = _object_key(config, source.label)
    destination = f"s3://{config.r2_bucket}/{key}"

    with (
        tempfile.TemporaryFile() as pg_error,
        tempfile.TemporaryFile() as age_error,
        tempfile.TemporaryFile() as upload_error,
        encrypted_path.open("wb") as encrypted_output,
    ):
        pg_process = None
        age_process = None
        try:
            pg_process = popen(
                _pg_dump_command(source),
                stdout=subprocess.PIPE,
                stderr=pg_error,
                env=pg_env,
            )
            if pg_process.stdout is None:
                raise BackupExecutionError("pg_dump output stream could not be opened.")

            age_process = popen(
                ["age", "--recipient", config.age_recipient],
                stdin=pg_process.stdout,
                stdout=encrypted_output,
                stderr=age_error,
                env=_base_tool_environment(),
            )
            pg_process.stdout.close()

            deadline = time.monotonic() + config.timeout_seconds
            age_status = age_process.wait(timeout=max(1, deadline - time.monotonic()))
            pg_status = pg_process.wait(timeout=max(1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            for process in (age_process, pg_process):
                if process is not None and process.poll() is None:
                    process.kill()
            for process in (age_process, pg_process):
                if process is not None:
                    process.wait()
            raise BackupExecutionError(f"{source.label} dump or encryption timed out.") from None
        except OSError as exc:
            for process in (age_process, pg_process):
                if process is not None and process.poll() is None:
                    process.kill()
            for process in (age_process, pg_process):
                if process is not None:
                    process.wait()
            raise BackupExecutionError(
                f"Required backup tool could not start ({type(exc).__name__})."
            ) from None
        finally:
            pgpass_path.unlink(missing_ok=True)

        if pg_status != 0:
            raise BackupExecutionError(f"{source.label} pg_dump failed (exit {pg_status}).")
        if age_status != 0:
            raise BackupExecutionError(f"{source.label} age encryption failed (exit {age_status}).")

        encrypted_output.flush()
        os.fsync(encrypted_output.fileno())

        upload_command = [
            "aws",
            "--no-cli-pager",
            "--endpoint-url",
            config.r2_endpoint_url,
            "--region",
            "auto",
            "s3",
            "cp",
            str(encrypted_path),
            destination,
            "--only-show-errors",
            "--no-progress",
        ]
        try:
            result = run(
                upload_command,
                env=_aws_environment(config),
                stdout=subprocess.DEVNULL,
                stderr=upload_error,
                timeout=config.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise BackupExecutionError(f"{source.label} encrypted upload timed out.") from None
        except OSError as exc:
            raise BackupExecutionError(
                f"R2 upload tool could not start ({type(exc).__name__})."
            ) from None
        if result.returncode != 0:
            raise BackupExecutionError(
                f"{source.label} encrypted upload failed (exit {result.returncode})."
            )
    return key


def run_backup(config: BackupConfig) -> tuple[int, list[str]]:
    missing_tools = [name for name in ("pg_dump", "age", "aws") if shutil.which(name) is None]
    if missing_tools:
        raise BackupConfigurationError(
            "Backup image is missing required tools: " + ", ".join(missing_tools) + "."
        )

    _log("backup_started", database_count=len(config.sources))
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="policy-db-backup-") as temporary:
        temp_dir = Path(temporary)
        for source in config.sources:
            try:
                key = _run_pipeline(source, config, temp_dir)
            except BackupExecutionError as exc:
                # These messages contain only a fixed database label, stage, and exit code.
                _log("backup_failed", source=source.label, reason=str(exc))
                failures.append(source.label)
                continue
            except Exception as exc:
                _log(
                    "backup_failed",
                    source=source.label,
                    reason=f"unexpected {type(exc).__name__}",
                )
                failures.append(source.label)
                continue
            _log("backup_uploaded", source=source.label, object_key=key)

    if failures:
        _log("backup_run_failed", failed_sources=failures)
        return 1, failures
    _log("backup_run_completed", database_count=len(config.sources))
    return 0, []


def main() -> int:
    try:
        config = load_config()
        status, _ = run_backup(config)
        return status
    except BackupConfigurationError as exc:
        _log("backup_configuration_error", reason=str(exc))
        return 2
    except Exception as exc:
        _log("backup_failed", reason=f"unexpected {type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
