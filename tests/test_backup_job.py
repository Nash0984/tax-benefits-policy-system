from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from backup.job import (
    BackupConfigurationError,
    BackupExecutionError,
    _aws_environment,
    _aws_json,
    _check_target,
    _object_key,
    _pg_dump_command,
    _run_pipeline,
    load_config,
    parse_database_url,
)

AGE_RECIPIENT = "age1" + "a" * 58
ACCOUNT_ID = "123456789012"
OPERATIONAL_KEY_ARN = (
    f"arn:aws:kms:us-east-1:{ACCOUNT_ID}:key/11111111-1111-4111-8111-111111111111"
)
FTI_KEY_ARN = (
    f"arn:aws:kms:us-east-1:{ACCOUNT_ID}:key/22222222-2222-4222-8222-222222222222"
)


def valid_env() -> dict[str, str]:
    return {
        "DATABASE_URL": "postgresql://backup_user:p%40ss%3Aword@db.example:5432/policy?sslmode=require",
        "BACKUP_DOMAIN": "operational",
        "AWS_REGION": "us-east-1",
        "AWS_ACCOUNT_ID": ACCOUNT_ID,
        "AWS_ACCESS_KEY_ID": "test-access-id",
        "AWS_SECRET_ACCESS_KEY": "test-secret-value",
        "BACKUP_BUCKET": "policy-system-operational-backups",
        "BACKUP_KMS_KEY_ARN": OPERATIONAL_KEY_ARN,
        "BACKUP_AGE_RECIPIENT": AGE_RECIPIENT,
        "BACKUP_PREFIX": "production",
        "BACKUP_RETENTION_DAYS": "30",
    }


def aws_result(command: list[str], value: dict[str, object]) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(command, 0, stdout=json.dumps(value))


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
        (
            "postgresql://user@db.example/policy?sslmode=require&sslmode=verify-full",
            "cannot repeat",
        ),
    ],
)
def test_database_url_rejects_unsupported_or_ambiguous_values(
    url: str, message: str
) -> None:
    with pytest.raises(BackupConfigurationError, match=message):
        parse_database_url("operational", url)


def test_aws_target_requires_a_matching_us_region_account_and_customer_key() -> None:
    env = valid_env()
    env["BACKUP_KMS_KEY_ARN"] = (
        f"arn:aws:kms:us-west-2:{ACCOUNT_ID}:key/11111111-1111-4111-8111-111111111111"
    )

    with pytest.raises(BackupConfigurationError, match="configured AWS account and region"):
        load_config(env)


@pytest.mark.parametrize(
    ("region", "message"),
    [("eu-west-1", "US AWS region"), ("us-east", "US AWS region"), ("", "AWS_REGION")],
)
def test_backup_region_must_be_a_specific_us_region(region: str, message: str) -> None:
    env = valid_env()
    env["AWS_REGION"] = region

    with pytest.raises(BackupConfigurationError, match=message):
        load_config(env)


def test_config_selects_one_fti_database_bucket_and_kms_key() -> None:
    env = valid_env()
    env.update(
        {
            "BACKUP_DOMAIN": "fti",
            "DATABASE_URL": "postgresql://fti_user:other@fti-db.example:5432/fti",
            "BACKUP_BUCKET": "policy-system-fti-backups",
            "BACKUP_KMS_KEY_ARN": FTI_KEY_ARN,
        }
    )

    config = load_config(env)

    assert config.source.label == "fti"
    assert config.source.bucket == "policy-system-fti-backups"
    assert config.source.kms_key_arn == FTI_KEY_ARN


def test_config_rejects_legacy_dual_database_configuration() -> None:
    env = valid_env()
    env["FTI_DATABASE_URL"] = "postgresql://fti_user:other@fti-db.example:5432/fti"

    with pytest.raises(BackupConfigurationError, match="separate FTI backup service"):
        load_config(env)


def test_config_rejects_unknown_backup_domain() -> None:
    env = valid_env()
    env["BACKUP_DOMAIN"] = "combined"

    with pytest.raises(BackupConfigurationError, match="BACKUP_DOMAIN"):
        load_config(env)


@pytest.mark.parametrize("prefix", ["production/../other", "/production", "production/"])
def test_prefix_rejects_traversal_and_ambiguous_slashes(prefix: str) -> None:
    env = valid_env()
    env["BACKUP_PREFIX"] = prefix

    with pytest.raises(BackupConfigurationError, match="BACKUP_PREFIX"):
        load_config(env)


def test_backup_key_is_timestamped_utc_and_scoped_under_prefix() -> None:
    config = load_config(valid_env())
    key = _object_key(config, "operational", datetime(2026, 12, 28, 8, 15, tzinfo=UTC))

    assert key.startswith("production/operational/2026/12/28/081500-")
    assert key.endswith(".dump.age")


def test_backup_prefix_defaults_to_production() -> None:
    env = valid_env()
    env.pop("BACKUP_PREFIX")

    assert load_config(env).prefix == "production"


def test_aws_environment_contains_only_the_selected_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    config = load_config(valid_env())
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:private@db.example/policy")
    monkeypatch.setenv("FTI_DATABASE_URL", "postgresql://fti:private@fti.example/fti")
    monkeypatch.setenv("APP_SECRET", "unrelated-secret")
    monkeypatch.setenv("AWS_PROFILE", "unexpected-profile")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "unexpected-session")

    env = _aws_environment(config)

    assert env["AWS_ACCESS_KEY_ID"] == "test-access-id"
    assert env["AWS_SECRET_ACCESS_KEY"] == "test-secret-value"
    assert env["AWS_DEFAULT_REGION"] == "us-east-1"
    assert env["AWS_EC2_METADATA_DISABLED"] == "true"
    assert env["AWS_CONFIG_FILE"] == "/dev/null"
    assert env["AWS_SHARED_CREDENTIALS_FILE"] == "/dev/null"
    assert "DATABASE_URL" not in env
    assert "FTI_DATABASE_URL" not in env
    assert "APP_SECRET" not in env
    assert "AWS_PROFILE" not in env
    assert env.get("AWS_SESSION_TOKEN") is None


def test_expired_job_deadline_prevents_an_aws_call() -> None:
    config = load_config(valid_env())
    calls: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="{}")

    with pytest.raises(BackupExecutionError, match="Backup job timed out"):
        _aws_json(
            config,
            ["s3api", "get-bucket-location", "--bucket", config.source.bucket],
            operation="test",
            run=fake_run,
            deadline=0,
        )

    assert calls == []


def test_preflight_requires_compliance_lock_kms_and_expiry_before_any_dump() -> None:
    config = load_config(valid_env())
    source = config.source
    calls: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        operation = command[command.index("s3api") + 1] if "s3api" in command else "describe-key"
        responses: dict[str, dict[str, object]] = {
            "get-bucket-location": {"LocationConstraint": None},
            "get-bucket-versioning": {"Status": "Enabled"},
            "get-object-lock-configuration": {
                "ObjectLockConfiguration": {
                    "ObjectLockEnabled": "Enabled",
                    "Rule": {"DefaultRetention": {"Mode": "COMPLIANCE", "Days": 30}},
                }
            },
            "get-bucket-encryption": {
                "ServerSideEncryptionConfiguration": {
                    "Rules": [
                        {
                            "ApplyServerSideEncryptionByDefault": {
                                "SSEAlgorithm": "aws:kms",
                                "KMSMasterKeyID": OPERATIONAL_KEY_ARN,
                            }
                        }
                    ]
                }
            },
            "get-public-access-block": {
                "PublicAccessBlockConfiguration": {
                    "BlockPublicAcls": True,
                    "IgnorePublicAcls": True,
                    "BlockPublicPolicy": True,
                    "RestrictPublicBuckets": True,
                }
            },
            "get-bucket-lifecycle-configuration": {
                "Rules": [
                    {
                        "Status": "Enabled",
                        "Prefix": "production/",
                        "Expiration": {"Days": 30},
                        "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
                    }
                ]
            },
            "describe-key": {
                "KeyMetadata": {
                    "Arn": OPERATIONAL_KEY_ARN,
                    "KeyState": "Enabled",
                    "KeyUsage": "ENCRYPT_DECRYPT",
                    "KeySpec": "SYMMETRIC_DEFAULT",
                    "KeyManager": "CUSTOMER",
                }
            },
        }
        return aws_result(command, responses[operation])

    _check_target(config, source, run=fake_run)

    assert len(calls) == 7
    assert all("--expected-bucket-owner" in command for command in calls if "s3api" in command)
    assert all(ACCOUNT_ID in command for command in calls if "--expected-bucket-owner" in command)


def test_preflight_fails_closed_when_bucket_lock_is_not_compliance() -> None:
    config = load_config(valid_env())
    source = config.source

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        operation = command[command.index("s3api") + 1]
        response: dict[str, object] = {
            "LocationConstraint": None,
        }
        if operation == "get-bucket-location":
            response = {"LocationConstraint": None}
        elif operation == "get-bucket-versioning":
            response = {"Status": "Enabled"}
        elif operation == "get-object-lock-configuration":
            response = {
                "ObjectLockConfiguration": {
                    "ObjectLockEnabled": "Enabled",
                    "Rule": {"DefaultRetention": {"Mode": "GOVERNANCE", "Days": 30}},
                }
            }
        return aws_result(command, response)

    with pytest.raises(BackupConfigurationError, match="Object Lock COMPLIANCE"):
        _check_target(config, source, run=fake_run)


def test_pipeline_encrypts_then_uploads_with_kms_and_verifies_retention(
    tmp_path: Path,
) -> None:
    config = load_config(valid_env())
    source = config.source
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

    aws_calls: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        aws_calls.append(command)
        if "s3api" not in command:
            return subprocess.CompletedProcess(command, 0)
        operation = command[command.index("s3api") + 1]
        if operation == "head-object":
            return aws_result(
                command,
                {
                    "ServerSideEncryption": "aws:kms",
                    "SSEKMSKeyId": OPERATIONAL_KEY_ARN,
                },
            )
        if operation == "get-object-retention":
            until = (datetime.now(UTC) + timedelta(days=31)).isoformat().replace("+00:00", "Z")
            return aws_result(
                command,
                {"Retention": {"Mode": "COMPLIANCE", "RetainUntilDate": until}},
            )
        raise AssertionError(f"unexpected AWS operation: {operation}")

    key = _run_pipeline(source, config, tmp_path, popen=fake_popen, run=fake_run)

    assert key.startswith("production/operational/")
    assert len(calls) == 2
    assert calls[0]["command"][0] == "pg_dump"
    assert calls[1]["command"][:2] == ["age", "--recipient"]
    assert calls[1]["command"][2] == AGE_RECIPIENT
    assert "DATABASE_URL" not in calls[0]["env"]
    assert "AWS_SECRET_ACCESS_KEY" not in calls[0]["env"]
    assert "AWS_SECRET_ACCESS_KEY" not in calls[1]["env"]
    assert pgpass_modes == [0o600]
    assert not Path(calls[0]["env"]["PGPASSFILE"]).exists()
    assert len(aws_calls) == 3
    upload_command = aws_calls[0]
    assert upload_command[upload_command.index("--sse") + 1] == "aws:kms"
    assert upload_command[upload_command.index("--sse-kms-key-id") + 1] == OPERATIONAL_KEY_ARN
    assert f"s3://{source.bucket}/{key}" in upload_command
    assert aws_calls[1][aws_calls[1].index("s3api") + 1] == "head-object"
    assert aws_calls[2][aws_calls[2].index("s3api") + 1] == "get-object-retention"
