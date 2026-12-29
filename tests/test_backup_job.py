from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from backup.job import (
    BackupConfigurationError,
    _aws_environment,
    _object_key,
    _pg_dump_command,
    _validate_endpoint,
    load_config,
    parse_database_url,
)

AGE_RECIPIENT = "age1" + "a" * 58


def valid_env() -> dict[str, str]:
    return {
        "DATABASE_URL": "postgresql://backup_user:p%40ss%3Aword@db.example:5432/policy?sslmode=require",
        "R2_ENDPOINT_URL": "https://0123456789abcdef0123456789abcdef.us.r2.cloudflarestorage.com",
        "R2_BUCKET": "tax-benefits-policy-backups",
        "R2_ACCESS_KEY_ID": "test-access-id",
        "R2_SECRET_ACCESS_KEY": "test-secret-value",
        "BACKUP_AGE_RECIPIENT": AGE_RECIPIENT,
        "BACKUP_PREFIX": "production",
    }


def test_database_connection_password_is_confined_to_private_pgpass_entry() -> None:
    source, identity = parse_database_url(
        "operational",
        "postgresql://backup_user:p%40ss%3Aword@db.example:5432/policy?sslmode=require",
    )

    assert "p%40ss" not in source.connection_uri
    assert "p@ss:word" not in source.connection_uri
    assert source.connection_uri == (
        "postgresql://backup_user@db.example:5432/policy?sslmode=require"
    )
    assert source.pgpass_entry.endswith(":p@ss\\:word")
    assert identity == ("db.example", 5432, "policy")
    assert "p@ss" not in json.dumps(_pg_dump_command(source))


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("https://db.example/policy", "must use PostgreSQL"),
        ("postgresql://user@db.example/", "must include host, user, and database"),
        ("postgresql://user@db.example//policy", "must include host, user, and database"),
        ("postgresql://user@db.example/policy#fragment", "must include host, user, and database"),
        ("postgresql://user:pass@db.example/policy?password=leak", "unsupported query settings"),
        ("postgresql://user:pass@db.example/policy?sslmode=unsafe", "invalid SSL mode"),
    ],
)
def test_database_url_rejects_unsupported_or_unsafe_values(url: str, message: str) -> None:
    with pytest.raises(BackupConfigurationError, match=message):
        parse_database_url("operational", url)


def test_loader_deduplicates_identical_operational_and_fti_database_targets() -> None:
    env = valid_env()
    env["FTI_DATABASE_URL"] = env["DATABASE_URL"]

    config = load_config(env)

    assert [source.label for source in config.sources] == ["operational"]
    assert config.prefix == "production"
    assert config.timeout_seconds == 14400


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://0123456789abcdef0123456789abcdef.us.r2.cloudflarestorage.com",
        "https://0123456789abcdef0123456789abcdef.r2.cloudflarestorage.com",
        "https://example.com",
        "https://0123456789abcdef0123456789abcdef.us.r2.cloudflarestorage.com/path",
    ],
)
def test_endpoint_requires_https_and_us_jurisdiction(endpoint: str) -> None:
    with pytest.raises(BackupConfigurationError):
        _validate_endpoint(endpoint)


def test_prefix_rejects_path_traversal() -> None:
    env = valid_env()
    env["BACKUP_PREFIX"] = "production/../other"

    with pytest.raises(BackupConfigurationError, match="BACKUP_PREFIX"):
        load_config(env)


@pytest.mark.parametrize("prefix", ["/production", "production/"])
def test_prefix_rejects_leading_or_trailing_slashes(prefix: str) -> None:
    env = valid_env()
    env["BACKUP_PREFIX"] = prefix

    with pytest.raises(BackupConfigurationError, match="BACKUP_PREFIX"):
        load_config(env)


def test_backup_key_is_timestamped_utc_and_scoped_under_prefix() -> None:
    config = load_config(valid_env())
    key = _object_key(config, "operational", datetime(2026, 12, 28, 8, 15, tzinfo=UTC))

    assert key.startswith("production/operational/2026/12/28/081500-")
    assert key.endswith(".dump.age")


def test_aws_environment_uses_only_explicit_r2_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config(valid_env())
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:private@db.example/policy")
    monkeypatch.setenv("APP_SECRET", "unrelated-secret")
    monkeypatch.setenv("AWS_PROFILE", "unexpected-profile")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "unexpected-session")

    env = _aws_environment(config)

    assert env["AWS_ACCESS_KEY_ID"] == "test-access-id"
    assert env["AWS_SECRET_ACCESS_KEY"] == "test-secret-value"
    assert env["AWS_DEFAULT_REGION"] == "auto"
    assert env["AWS_EC2_METADATA_DISABLED"] == "true"
    assert "DATABASE_URL" not in env
    assert "APP_SECRET" not in env
    assert "AWS_PROFILE" not in env
    assert "AWS_SESSION_TOKEN" not in env


def test_pipeline_uploads_only_after_dump_and_encryption_succeed(tmp_path: Path) -> None:
    from backup.job import _run_pipeline

    env = valid_env()
    config = load_config(env)
    source = config.sources[0]
    calls: list[dict[str, object]] = []
    pgpass_modes: list[int] = []
    encrypted_content = b"age-encrypted-fixture"

    class FakeProcess:
        def __init__(self, *, stdout: object = None) -> None:
            self.stdout = stdout
            self.returncode = 0

        def wait(self, timeout: float | None = None) -> int:
            return int(self.returncode)

        def poll(self) -> int:
            return int(self.returncode)

        def kill(self) -> None:
            self.returncode = -9

    def fake_popen(command: list[str], **kwargs: object) -> FakeProcess:
        calls.append({"command": command, **kwargs})
        index = len(calls)
        if index == 1:
            pgpass_path = Path(kwargs["env"]["PGPASSFILE"])
            pgpass_modes.append(pgpass_path.stat().st_mode & 0o777)
            return FakeProcess(stdout=Mock(close=Mock()))
        if index == 2:
            output = kwargs["stdout"]
            output.write(encrypted_content)
            return FakeProcess()
        raise AssertionError("unexpected subprocess")

    upload = Mock(return_value=subprocess.CompletedProcess([], 0))
    key = _run_pipeline(source, config, tmp_path, popen=fake_popen, run=upload)

    assert key.startswith("production/operational/")
    assert len(calls) == 2
    assert calls[0]["command"][0] == "pg_dump"
    assert calls[1]["command"][:2] == ["age", "--recipient"]
    assert calls[1]["command"][2] == AGE_RECIPIENT
    assert calls[0]["env"]["PGPASSFILE"]
    assert "DATABASE_URL" not in calls[0]["env"]
    assert "R2_SECRET_ACCESS_KEY" not in calls[0]["env"]
    assert "R2_SECRET_ACCESS_KEY" not in calls[1]["env"]
    assert pgpass_modes == [0o600]
    assert not Path(calls[0]["env"]["PGPASSFILE"]).exists()
    upload_command = upload.call_args.args[0]
    uploaded_file = Path(upload_command[8])
    assert uploaded_file.read_bytes() == encrypted_content
    assert upload_command[9].startswith("s3://tax-benefits-policy-backups/production/operational/")
    assert upload_command[-2:] == ["--only-show-errors", "--no-progress"]
