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
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit


class BackupConfigurationError(ValueError):
    """The backup service or its AWS target is missing required configuration."""


class BackupExecutionError(RuntimeError):
    """A backup tool failed without exposing its captured output."""


@dataclass(frozen=True)
class DatabaseConnection:
    label: str
    connection_uri: str
    pgpass_entry: str


@dataclass(frozen=True)
class BackupSource:
    database: DatabaseConnection
    bucket: str
    kms_key_arn: str

    @property
    def label(self) -> str:
        return self.database.label


@dataclass(frozen=True)
class BackupConfig:
    source: BackupSource
    aws_region: str
    aws_account_id: str
    age_recipient: str
    prefix: str
    retention_days: int
    timeout_seconds: int
    aws_access_key_id: str | None
    aws_secret_access_key: str | None
    aws_session_token: str | None
    aws_role_arn: str | None
    aws_web_identity_token_file: str | None


def _escape_pgpass_field(value: str) -> str:
    if any(char in value for char in ("\x00", "\n", "\r")):
        raise BackupConfigurationError(
            "Database connection details contain an invalid control character."
        )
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


def parse_database_url(
    label: str, database_url: str
) -> tuple[DatabaseConnection, tuple[str, int, str]]:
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
            raise BackupConfigurationError(
                f"{label} database URL must include host, user, and database."
            )
        if "," in parsed.hostname:
            raise BackupConfigurationError(
                f"{label} database URL must identify exactly one host."
            )
        port = parsed.port or 5432
        username = unquote(parsed.username)
        password = unquote(parsed.password or "")
        database_name = unquote(parsed.path[1:])
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, BackupConfigurationError):
            raise
        raise BackupConfigurationError(f"{label} database URL is invalid.") from None

    if not username or not database_name or "/" in database_name:
        raise BackupConfigurationError(
            f"{label} database URL must identify exactly one database and user."
        )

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
        raise BackupConfigurationError(
            f"{label} database URL has an invalid query string."
        ) from None
    query_keys = [key for key, _ in query_items]
    if len(set(query_keys)) != len(query_keys):
        raise BackupConfigurationError(
            f"{label} database URL cannot repeat connection settings."
        )
    if any(key not in allowed_query for key, _ in query_items):
        raise BackupConfigurationError(
            f"{label} database URL has unsupported query settings; "
            "use standard libpq TLS settings only."
        )
    for key, value in query_items:
        if any(char in value for char in ("\x00", "\n", "\r")):
            raise BackupConfigurationError(
                f"{label} database URL contains an invalid connection setting."
            )
        if key == "sslmode" and value not in {
            "disable",
            "allow",
            "prefer",
            "require",
            "verify-ca",
            "verify-full",
        }:
            raise BackupConfigurationError(
                f"{label} database URL has an invalid SSL mode."
            )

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
    return DatabaseConnection(label, safe_uri, pgpass), (
        parsed.hostname,
        port,
        database_name,
    )


def _required(env: dict[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise BackupConfigurationError(f"{name} is required.")
    return value


def _bucket_name(name: str, variable: str) -> str:
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", name)
        or name.startswith(("xn--", "sthree-", "amzn-s3-demo-"))
        or name.endswith(("-s3alias", "--ol-s3", "--x-s3", "--table-s3"))
    ):
        raise BackupConfigurationError(
            f"{variable} must be a lowercase S3 bucket name using letters, digits, and hyphens."
        )
    return name


def _kms_key_arn(value: str, *, region: str, account_id: str, variable: str) -> str:
    match = re.fullmatch(
        r"arn:(aws|aws-us-gov):kms:([a-z0-9-]+):(\d{12}):key/"
        r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
        value,
    )
    expected_partition = "aws-us-gov" if region.startswith("us-gov-") else "aws"
    if (
        not match
        or match.group(1) != expected_partition
        or match.group(2) != region
        or match.group(3) != account_id
    ):
        raise BackupConfigurationError(
            f"{variable} must be a customer-managed KMS key ARN in the configured AWS account and region."
        )
    return value


def load_config(env: dict[str, str] | None = None) -> BackupConfig:
    values = dict(os.environ if env is None else env)
    region = _required(values, "AWS_REGION")
    if not re.fullmatch(r"us(?:-gov)?-[a-z0-9-]+-\d+", region):
        raise BackupConfigurationError("AWS_REGION must identify a US AWS region.")
    account_id = _required(values, "AWS_ACCOUNT_ID")
    if not re.fullmatch(r"\d{12}", account_id):
        raise BackupConfigurationError("AWS_ACCOUNT_ID must be a 12-digit AWS account ID.")
    age_recipient = _required(values, "BACKUP_AGE_RECIPIENT")
    if not re.fullmatch(r"age1[0-9a-z]{58}", age_recipient):
        raise BackupConfigurationError(
            "BACKUP_AGE_RECIPIENT must be an age X25519 public recipient."
        )

    domain = _required(values, "BACKUP_DOMAIN")
    if domain not in {"operational", "fti"}:
        raise BackupConfigurationError("BACKUP_DOMAIN must be operational or fti.")
    bucket = _bucket_name(_required(values, "BACKUP_BUCKET"), "BACKUP_BUCKET")
    key_arn = _kms_key_arn(
        _required(values, "BACKUP_KMS_KEY_ARN"),
        region=region,
        account_id=account_id,
        variable="BACKUP_KMS_KEY_ARN",
    )
    if values.get("FTI_DATABASE_URL", "").strip():
        raise BackupConfigurationError(
            "This worker handles one database only; configure FTI_DATABASE_URL as DATABASE_URL "
            "on a separate FTI backup service."
        )
    database, _ = parse_database_url(domain, _required(values, "DATABASE_URL"))
    source = BackupSource(database, bucket, key_arn)

    prefix = values.get("BACKUP_PREFIX", "production").strip()
    if not prefix:
        raise BackupConfigurationError("BACKUP_PREFIX cannot be empty.")
    if (
        len(prefix) > 200
        or prefix.startswith("/")
        or prefix.endswith("/")
        or any(
            not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", part)
            or part in {".", ".."}
            for part in prefix.split("/")
        )
    ):
        raise BackupConfigurationError(
            "BACKUP_PREFIX must contain safe lowercase object-key segments."
        )

    try:
        retention_days = int(values.get("BACKUP_RETENTION_DAYS", "30"))
        timeout_seconds = int(values.get("BACKUP_TIMEOUT_SECONDS", "14400"))
    except ValueError:
        raise BackupConfigurationError(
            "Backup retention and timeout settings must be integers."
        ) from None
    if not 30 <= retention_days <= 3650:
        raise BackupConfigurationError(
            "BACKUP_RETENTION_DAYS must be between 30 and 3650."
        )
    if not 300 <= timeout_seconds <= 86400:
        raise BackupConfigurationError(
            "BACKUP_TIMEOUT_SECONDS must be between 300 and 86400."
        )

    access_key_id = values.get("AWS_ACCESS_KEY_ID", "").strip() or None
    secret_access_key = values.get("AWS_SECRET_ACCESS_KEY", "").strip() or None
    session_token = values.get("AWS_SESSION_TOKEN", "").strip() or None
    role_arn = values.get("AWS_ROLE_ARN", "").strip() or None
    token_file = values.get("AWS_WEB_IDENTITY_TOKEN_FILE", "").strip() or None
    static_pair = bool(access_key_id) and bool(secret_access_key)
    web_identity_pair = bool(role_arn) and bool(token_file)
    if bool(access_key_id) != bool(secret_access_key):
        raise BackupConfigurationError(
            "AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY must be set together."
        )
    if bool(role_arn) != bool(token_file):
        raise BackupConfigurationError(
            "AWS_ROLE_ARN and AWS_WEB_IDENTITY_TOKEN_FILE must be set together."
        )
    if static_pair == web_identity_pair:
        raise BackupConfigurationError(
            "Configure exactly one AWS identity: access keys or web identity."
        )
    if session_token and not static_pair:
        raise BackupConfigurationError(
            "AWS_SESSION_TOKEN can only be used with access-key credentials."
        )
    if role_arn and not re.fullmatch(
        rf"arn:{'aws-us-gov' if region.startswith('us-gov-') else 'aws'}:"
        rf"iam::{account_id}:role/[A-Za-z0-9+=,.@_/-]+",
        role_arn,
    ):
        raise BackupConfigurationError(
            "AWS_ROLE_ARN must identify an IAM role in the configured AWS account."
        )

    return BackupConfig(
        source=source,
        aws_region=region,
        aws_account_id=account_id,
        age_recipient=age_recipient,
        prefix=prefix,
        retention_days=retention_days,
        timeout_seconds=timeout_seconds,
        aws_access_key_id=access_key_id,
        aws_secret_access_key=secret_access_key,
        aws_session_token=session_token,
        aws_role_arn=role_arn,
        aws_web_identity_token_file=token_file,
    )


def _log(event: str, **fields: object) -> None:
    print(
        json.dumps(
            {"timestamp": datetime.now(UTC).isoformat(), "event": event, **fields},
            separators=(",", ":"),
            sort_keys=True,
        ),
        flush=True,
    )


def _pg_dump_command(database: DatabaseConnection) -> list[str]:
    return [
        "pg_dump",
        "--no-password",
        "--no-owner",
        "--no-acl",
        "--format=custom",
        "--compress=6",
        "--dbname",
        database.connection_uri,
    ]


def _aws_environment(config: BackupConfig) -> dict[str, str]:
    env = _base_tool_environment()
    env.update(
        {
            "AWS_DEFAULT_REGION": config.aws_region,
            "AWS_REGION": config.aws_region,
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_CONFIG_FILE": "/dev/null",
            "AWS_SHARED_CREDENTIALS_FILE": "/dev/null",
        }
    )
    if config.aws_access_key_id and config.aws_secret_access_key:
        env["AWS_ACCESS_KEY_ID"] = config.aws_access_key_id
        env["AWS_SECRET_ACCESS_KEY"] = config.aws_secret_access_key
        if config.aws_session_token:
            env["AWS_SESSION_TOKEN"] = config.aws_session_token
    elif config.aws_role_arn and config.aws_web_identity_token_file:
        if not Path(config.aws_web_identity_token_file).is_file():
            raise BackupConfigurationError(
                "AWS_WEB_IDENTITY_TOKEN_FILE does not point to a readable token file."
            )
        env["AWS_ROLE_ARN"] = config.aws_role_arn
        env["AWS_WEB_IDENTITY_TOKEN_FILE"] = config.aws_web_identity_token_file
    return env


def _aws_command(config: BackupConfig, *arguments: str) -> list[str]:
    return [
        "aws",
        "--no-cli-pager",
        "--region",
        config.aws_region,
        *arguments,
    ]


def _remaining_timeout(config: BackupConfig, deadline: float | None) -> float:
    if deadline is None:
        return config.timeout_seconds
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise BackupExecutionError("Backup job timed out.")
    return remaining


RunCommand = Callable[..., subprocess.CompletedProcess[Any]]


def _aws_json(
    config: BackupConfig,
    arguments: list[str],
    *,
    operation: str,
    run: RunCommand = subprocess.run,
    deadline: float | None = None,
) -> dict[str, Any]:
    command = _aws_command(config, *arguments, "--output", "json")
    with tempfile.TemporaryFile() as error_output:
        try:
            result = run(
                command,
                env=_aws_environment(config),
                stdout=subprocess.PIPE,
                stderr=error_output,
                text=True,
                timeout=_remaining_timeout(config, deadline),
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise BackupExecutionError(f"AWS {operation} timed out.") from None
        except OSError as exc:
            raise BackupExecutionError(
                f"AWS {operation} could not start ({type(exc).__name__})."
            ) from None
    if result.returncode != 0:
        raise BackupExecutionError(
            f"AWS {operation} failed (exit {result.returncode})."
        )
    try:
        value = json.loads(result.stdout or "{}")
    except (TypeError, json.JSONDecodeError):
        raise BackupExecutionError(f"AWS {operation} returned invalid JSON.") from None
    if not isinstance(value, dict):
        raise BackupExecutionError(f"AWS {operation} returned an invalid response.")
    return value


def _check_target(
    config: BackupConfig,
    source: BackupSource,
    *,
    run: RunCommand,
    deadline: float | None = None,
) -> None:
    bucket_args = [
        "--bucket",
        source.bucket,
        "--expected-bucket-owner",
        config.aws_account_id,
    ]
    location = _aws_json(
        config,
        ["s3api", "get-bucket-location", *bucket_args],
        operation=f"{source.label} bucket ownership check",
        run=run,
        deadline=deadline,
    )
    location_constraint = location.get("LocationConstraint") or "us-east-1"
    if location_constraint != config.aws_region:
        raise BackupConfigurationError(
            f"{source.label} backup bucket is not in AWS_REGION."
        )

    versioning = _aws_json(
        config,
        ["s3api", "get-bucket-versioning", *bucket_args],
        operation=f"{source.label} bucket versioning check",
        run=run,
        deadline=deadline,
    )
    if versioning.get("Status") != "Enabled":
        raise BackupConfigurationError(
            f"{source.label} backup bucket must have versioning enabled."
        )

    lock_config = _aws_json(
        config,
        ["s3api", "get-object-lock-configuration", *bucket_args],
        operation=f"{source.label} Object Lock check",
        run=run,
        deadline=deadline,
    ).get("ObjectLockConfiguration", {})
    default_retention = lock_config.get("Rule", {}).get("DefaultRetention", {})
    if (
        lock_config.get("ObjectLockEnabled") != "Enabled"
        or default_retention.get("Mode") != "COMPLIANCE"
        or default_retention.get("Days") != config.retention_days
    ):
        raise BackupConfigurationError(
            f"{source.label} backup bucket must enforce "
            f"{config.retention_days}-day Object Lock COMPLIANCE retention."
        )

    encryption_config = _aws_json(
        config,
        ["s3api", "get-bucket-encryption", *bucket_args],
        operation=f"{source.label} SSE-KMS check",
        run=run,
        deadline=deadline,
    ).get("ServerSideEncryptionConfiguration", {})
    encryption_rules = encryption_config.get("Rules", [])
    if not any(
        rule.get("ApplyServerSideEncryptionByDefault", {}).get("SSEAlgorithm") == "aws:kms"
        and rule.get("ApplyServerSideEncryptionByDefault", {}).get("KMSMasterKeyID")
        == source.kms_key_arn
        for rule in encryption_rules
    ):
        raise BackupConfigurationError(
            f"{source.label} backup bucket must default to its configured customer-managed KMS key."
        )

    public_access = _aws_json(
        config,
        ["s3api", "get-public-access-block", *bucket_args],
        operation=f"{source.label} public-access check",
        run=run,
        deadline=deadline,
    ).get("PublicAccessBlockConfiguration", {})
    required_block_flags = (
        "BlockPublicAcls",
        "IgnorePublicAcls",
        "BlockPublicPolicy",
        "RestrictPublicBuckets",
    )
    if not all(public_access.get(flag) is True for flag in required_block_flags):
        raise BackupConfigurationError(
            f"{source.label} backup bucket must block all public access."
        )

    lifecycle_config = _aws_json(
        config,
        ["s3api", "get-bucket-lifecycle-configuration", *bucket_args],
        operation=f"{source.label} lifecycle check",
        run=run,
        deadline=deadline,
    )
    expected_prefix = f"{config.prefix}/"
    matching_rule = next(
        (
            rule
            for rule in lifecycle_config.get("Rules", [])
            if rule.get("Status") == "Enabled"
            and (
                rule.get("Prefix")
                or rule.get("Filter", {}).get("Prefix", "")
            )
            == expected_prefix
        ),
        None,
    )
    if (
        matching_rule is None
        or matching_rule.get("Expiration", {}).get("Days") != config.retention_days
        or matching_rule.get("AbortIncompleteMultipartUpload", {}).get(
            "DaysAfterInitiation"
        )
        != 7
    ):
        raise BackupConfigurationError(
            f"{source.label} backup bucket must expire {expected_prefix} objects after "
            f"{config.retention_days} days and abort incomplete uploads after 7 days."
        )

    kms_metadata = _aws_json(
        config,
        ["kms", "describe-key", "--key-id", source.kms_key_arn],
        operation=f"{source.label} KMS key check",
        run=run,
        deadline=deadline,
    ).get("KeyMetadata", {})
    if (
        kms_metadata.get("Arn") != source.kms_key_arn
        or kms_metadata.get("KeyState") != "Enabled"
        or kms_metadata.get("KeyUsage") != "ENCRYPT_DECRYPT"
        or kms_metadata.get("KeySpec") != "SYMMETRIC_DEFAULT"
        or kms_metadata.get("KeyManager") != "CUSTOMER"
    ):
        raise BackupConfigurationError(
            f"{source.label} backup KMS key must be an enabled customer-managed symmetric key."
        )


def _object_key(
    config: BackupConfig, label: str, now: datetime | None = None
) -> str:
    instant = now or datetime.now(UTC)
    if instant.tzinfo is None:
        raise ValueError("Backup timestamps must include a timezone.")
    instant = instant.astimezone(UTC)
    suffix = uuid.uuid4().hex[:12]
    return (
        f"{config.prefix}/{label}/{instant:%Y/%m/%d}/"
        f"{instant:%H%M%S}-{suffix}.dump.age"
    )


def _verify_uploaded_object(
    config: BackupConfig,
    source: BackupSource,
    key: str,
    *,
    run: RunCommand,
    deadline: float | None = None,
) -> None:
    object_args = [
        "--bucket",
        source.bucket,
        "--key",
        key,
        "--expected-bucket-owner",
        config.aws_account_id,
    ]
    head = _aws_json(
        config,
        ["s3api", "head-object", *object_args],
        operation=f"{source.label} uploaded-object encryption check",
        run=run,
        deadline=deadline,
    )
    if (
        head.get("ServerSideEncryption") != "aws:kms"
        or head.get("SSEKMSKeyId") != source.kms_key_arn
    ):
        raise BackupExecutionError(
            f"{source.label} uploaded object did not use the required KMS key."
        )

    retention = _aws_json(
        config,
        ["s3api", "get-object-retention", *object_args],
        operation=f"{source.label} uploaded-object retention check",
        run=run,
        deadline=deadline,
    ).get("Retention", {})
    raw_date = retention.get("RetainUntilDate")
    try:
        retain_until = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        raise BackupExecutionError(
            f"{source.label} uploaded object has no valid compliance-retention date."
        ) from None
    required_until = datetime.now(UTC) + timedelta(days=config.retention_days) - timedelta(
        hours=1
    )
    if (
        retention.get("Mode") != "COMPLIANCE"
        or retain_until.tzinfo is None
        or retain_until.astimezone(UTC) < required_until
    ):
        raise BackupExecutionError(
            f"{source.label} uploaded object does not have the required "
            "Object Lock COMPLIANCE retention."
        )


def _run_pipeline(
    source: BackupSource,
    config: BackupConfig,
    temp_dir: Path,
    *,
    popen: Callable[..., subprocess.Popen[Any]] = subprocess.Popen,
    run: RunCommand = subprocess.run,
    deadline: float | None = None,
) -> str:
    _remaining_timeout(config, deadline)
    pgpass_path = temp_dir / f"{source.label}.pgpass"
    encrypted_path = temp_dir / f"{source.label}.dump.age"
    try:
        descriptor = os.open(pgpass_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as pgpass_file:
            pgpass_file.write(source.database.pgpass_entry + "\n")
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
    destination = f"s3://{source.bucket}/{_object_key(config, source.label)}"
    key = destination.removeprefix(f"s3://{source.bucket}/")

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
                _pg_dump_command(source.database),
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

            age_status = age_process.wait(timeout=_remaining_timeout(config, deadline))
            pg_status = pg_process.wait(timeout=_remaining_timeout(config, deadline))
        except subprocess.TimeoutExpired:
            for process in (age_process, pg_process):
                if process is not None and process.poll() is None:
                    process.kill()
            for process in (age_process, pg_process):
                if process is not None:
                    process.wait()
            raise BackupExecutionError(f"{source.label} dump or encryption timed out.") from None
        except BackupExecutionError:
            for process in (age_process, pg_process):
                if process is not None and process.poll() is None:
                    process.kill()
            for process in (age_process, pg_process):
                if process is not None:
                    process.wait()
            raise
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
        upload_command = _aws_command(
            config,
            "s3",
            "cp",
            str(encrypted_path),
            destination,
            "--sse",
            "aws:kms",
            "--sse-kms-key-id",
            source.kms_key_arn,
            "--only-show-errors",
            "--no-progress",
        )
        try:
            result = run(
                upload_command,
                env=_aws_environment(config),
                stdout=subprocess.DEVNULL,
                stderr=upload_error,
                timeout=_remaining_timeout(config, deadline),
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise BackupExecutionError(f"{source.label} encrypted upload timed out.") from None
        except OSError as exc:
            raise BackupExecutionError(
                f"AWS S3 upload tool could not start ({type(exc).__name__})."
            ) from None
        if result.returncode != 0:
            raise BackupExecutionError(
                f"{source.label} encrypted upload failed (exit {result.returncode})."
            )

        _verify_uploaded_object(config, source, key, run=run, deadline=deadline)
    return key


def run_backup(config: BackupConfig) -> tuple[int, list[str]]:
    missing_tools = [
        name for name in ("pg_dump", "age", "aws") if shutil.which(name) is None
    ]
    if missing_tools:
        raise BackupConfigurationError(
            "Backup image is missing required tools: " + ", ".join(missing_tools) + "."
        )

    if config.aws_web_identity_token_file and not Path(
        config.aws_web_identity_token_file
    ).is_file():
        raise BackupConfigurationError(
            "AWS_WEB_IDENTITY_TOKEN_FILE does not point to a readable token file."
        )

    deadline = time.monotonic() + config.timeout_seconds
    source = config.source
    _log("backup_preflight_started", target_count=1)
    _check_target(config, source, run=subprocess.run, deadline=deadline)
    _log("backup_preflight_passed", target_count=1)
    _log("backup_started", database_count=1)
    with tempfile.TemporaryDirectory(prefix="policy-db-backup-") as temporary:
        try:
            key = _run_pipeline(
                source, config, Path(temporary), deadline=deadline
            )
        except BackupExecutionError as exc:
            _log("backup_failed", source=source.label, reason=str(exc))
            _log("backup_run_failed", failed_sources=[source.label])
            return 1, [source.label]
        except Exception as exc:
            _log(
                "backup_failed",
                source=source.label,
                reason=f"unexpected {type(exc).__name__}",
            )
            _log("backup_run_failed", failed_sources=[source.label])
            return 1, [source.label]
    _log("backup_uploaded", source=source.label, bucket=source.bucket, object_key=key)
    _log("backup_run_completed", database_count=1)
    return 0, []


def main() -> int:
    try:
        config = load_config()
        status, _ = run_backup(config)
        return status
    except BackupConfigurationError as exc:
        _log("backup_configuration_error", reason=str(exc))
        return 2
    except BackupExecutionError as exc:
        _log("backup_preflight_failed", reason=str(exc))
        return 1
    except Exception as exc:
        _log("backup_failed", reason=f"unexpected {type(exc).__name__}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
