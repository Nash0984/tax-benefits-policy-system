"""Agency-bound resident invitation storage and sign-in checks."""

from __future__ import annotations

import psycopg
import pytest
from isolated_postgres import isolated_postgres

from policy_system.persistence.resident_invitations import (
    ResidentInvitationStore,
    normalize_resident_email,
)


def test_resident_invitation_is_hashed_single_use_and_agency_scoped() -> None:
    from pathlib import Path

    migration = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "026_resident_upload_invitations.sql"
    ).read_text(encoding="utf-8")

    with isolated_postgres(
        "resident-invitations-",
        "PostgreSQL server tools are not installed",
        port=55453,
    ) as admin:
        admin.execute(
            """
            CREATE ROLE policy_app_runtime
                LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            """,
        )
        admin.execute(migration)
        socket_path = str(admin.info.host)
        port = admin.info.port

        def connect_as_runtime(_database_url: str) -> psycopg.Connection:
            connection = psycopg.connect(
                host=socket_path,
                port=port,
                dbname="postgres",
                user="rules_test",
            )
            connection.execute("SET ROLE policy_app_runtime;")
            return connection

        store = ResidentInvitationStore(
            "test-only",
            "x" * 40,
            connect_factory=connect_as_runtime,
        )
        invitation = store.create(
            email="Resident.Example+Test@gmail.com",
            agency_id="pa_dhs",
            created_by_subject="agency-supervisor",
            created_by_role="supervisor",
            aal_level="AAL2",
        )
        token = str(invitation["token"])
        invitation_id = str(invitation["invitation_id"])

        active = store.list_active(
            agency_id="pa_dhs",
            role="supervisor",
            aal_level="AAL2",
            subject="agency-supervisor",
        )
        assert [item["invitation_id"] for item in active] == [invitation_id]
        assert store.list_active(
            agency_id="other_agency",
            role="supervisor",
            aal_level="AAL2",
            subject="other-supervisor",
        ) == []

        stored = admin.execute(
            """
            SELECT token_sha256, recipient_email_hmac
            FROM resident_upload_invitations
            WHERE invitation_id = %s;
            """,
            (invitation_id,),
        ).fetchone()
        assert token not in stored
        assert "resident.example+test@gmail.com" not in stored
        assert len(stored[0]) == len(stored[1]) == 64

        with connect_as_runtime("test-only") as connection:
            with connection.cursor() as cursor:
                store._set_context(
                    cursor,
                    agency_id="",
                    role_code="applicant",
                    aal_level="AAL1",
                    principal_sub="resident-subject",
                    token_digest=store._token_digest(token),
                    email_digest=store._email_digest("resident.example+test@gmail.com"),
                )
                cursor.execute(
                    """
                    SELECT current_setting('app.role_code', true),
                           current_setting('app.principal_sub', true),
                           current_setting('app.invitation_token_sha256', true),
                           current_setting('app.invitation_email_hmac', true);
                    """,
                )
                assert cursor.fetchone() == (
                    "applicant",
                    "resident-subject",
                    store._token_digest(token),
                    store._email_digest("resident.example+test@gmail.com"),
                )

        assert store.redeem(
            token=token,
            verified_email="someone-else@gmail.com",
            subject="resident-subject",
        ) is None
        assert store.redeem(
            token=token,
            verified_email="resident.example+test@GMAIL.COM",
            subject="resident-subject",
        ) == "pa_dhs"
        assert store.redeem(
            token=token,
            verified_email="resident.example+test@gmail.com",
            subject="resident-subject",
        ) is None
        redeemed = admin.execute(
            """
            SELECT token_sha256, recipient_email_hmac
            FROM resident_upload_invitations
            WHERE invitation_id = %s;
            """,
            (invitation_id,),
        ).fetchone()
        assert redeemed == stored
        assert store.list_active(
            agency_id="pa_dhs",
            role="supervisor",
            aal_level="AAL2",
            subject="agency-supervisor",
        ) == []


def test_resident_invitation_can_be_revoked_before_redemption() -> None:
    from pathlib import Path

    migration = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "026_resident_upload_invitations.sql"
    ).read_text(encoding="utf-8")

    with isolated_postgres(
        "resident-invitation-revoke-",
        "PostgreSQL server tools are not installed",
        port=55454,
    ) as admin:
        admin.execute(
            """
            CREATE ROLE policy_app_runtime
                LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            """,
        )
        admin.execute(migration)
        socket_path = str(admin.info.host)
        port = admin.info.port

        def connect_as_runtime(_database_url: str) -> psycopg.Connection:
            connection = psycopg.connect(
                host=socket_path,
                port=port,
                dbname="postgres",
                user="rules_test",
            )
            connection.execute("SET ROLE policy_app_runtime;")
            return connection

        store = ResidentInvitationStore(
            "test-only",
            "x" * 40,
            connect_factory=connect_as_runtime,
        )
        invitation = store.create(
            email="resident@example.org",
            agency_id="pa_dhs",
            created_by_subject="agency-supervisor",
            created_by_role="supervisor",
            aal_level="AAL2",
        )
        invitation_id = invitation["invitation_id"]
        token = str(invitation["token"])

        from uuid import UUID

        assert not store.revoke(
            invitation_id=UUID(str(invitation_id)),
            agency_id="other_agency",
            role="supervisor",
            aal_level="AAL2",
            subject="other-supervisor",
        )
        assert store.revoke(
            invitation_id=UUID(str(invitation_id)),
            agency_id="pa_dhs",
            role="supervisor",
            aal_level="AAL2",
            subject="agency-supervisor",
        )
        assert store.redeem(
            token=token,
            verified_email="resident@example.org",
            subject="resident-subject",
        ) is None
        revoked = admin.execute(
            """
            SELECT token_sha256, recipient_email_hmac
            FROM resident_upload_invitations
            WHERE invitation_id = %s;
            """,
            (str(invitation_id),),
        ).fetchone()
        assert revoked == (None, None)


@pytest.mark.parametrize(
    "value",
    ["", "not-an-email", "two@@example.org", "user..name@example.org", "a" * 250 + "@x.org"],
)
def test_resident_invitation_email_is_validated(value: str) -> None:
    with pytest.raises(ValueError, match="valid email"):
        normalize_resident_email(value)


def test_resident_invitation_email_normalization_is_stable() -> None:
    assert normalize_resident_email(" Resident.Example+Tag@Example.ORG ") == (
        "resident.example+tag@example.org"
    )
