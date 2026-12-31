"""One-time invitations, each for one agency, for resident document uploads."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg

INVITATION_TTL = timedelta(days=7)
MAX_ACTIVE_INVITATIONS_PER_AGENCY = 100
_EMAIL_PATTERN = re.compile(
    r"[A-Z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}"
    r"@[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?"
    r"(?:\.[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?)+",
    re.IGNORECASE,
)
_AGENCY_PATTERN = re.compile(r"[A-Za-z0-9.:_-]{1,128}")
_INVITE_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


def normalize_resident_email(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a valid email address.")
    normalized = value.strip().casefold()
    local_part, separator, _domain = normalized.partition("@")
    if (
        not separator
        or len(normalized) > 254
        or not _EMAIL_PATTERN.fullmatch(normalized)
        or local_part.startswith(".")
        or local_part.endswith(".")
        or ".." in local_part
    ):
        raise ValueError("Enter a valid email address.")
    return normalized


def _validated_subject(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 255:
        raise ValueError("The verified account is not valid for an invitation.")
    if any(ord(char) < 32 for char in value):
        raise ValueError("The verified account is not valid for an invitation.")
    return value


def _validated_agency(value: str) -> str:
    if not isinstance(value, str) or not _AGENCY_PATTERN.fullmatch(value):
        raise ValueError("A valid agency assignment is required.")
    return value


class ResidentInvitationStore:
    """PostgreSQL store that never persists raw invite tokens or email addresses."""

    def __init__(
        self,
        database_url: str,
        session_secret: str,
        *,
        connect_factory: Callable[[str], Any] | None = None,
    ) -> None:
        if not database_url.strip():
            raise ValueError("DATABASE_URL is required for resident invitations.")
        if len(session_secret) < 32:
            raise ValueError("SESSION_SECRET must contain at least 32 characters.")
        self._database_url = database_url
        self._email_hmac_key = session_secret.encode("utf-8")
        self._connect = connect_factory or psycopg.connect

    @classmethod
    def from_environment(cls) -> ResidentInvitationStore | None:
        database_url = os.environ.get("DATABASE_URL", "").strip()
        session_secret = os.environ.get("SESSION_SECRET", "").strip()
        if not database_url or len(session_secret) < 32:
            return None
        return cls(database_url, session_secret)

    def _email_digest(self, value: str) -> str:
        email = normalize_resident_email(value)
        payload = b"resident-upload-invitation-email-v1:" + email.encode("utf-8")
        return hmac.new(self._email_hmac_key, payload, hashlib.sha256).hexdigest()

    @staticmethod
    def _token_digest(value: str) -> str:
        if not isinstance(value, str) or not _INVITE_TOKEN_PATTERN.fullmatch(value):
            raise ValueError("This invitation link is not valid.")
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    @staticmethod
    def _set_context(
        cursor: Any,
        *,
        agency_id: str,
        role_code: str,
        aal_level: str,
        principal_sub: str = "",
        token_digest: str = "",
        email_digest: str = "",
    ) -> None:
        settings = (
            ("app.agency_id", agency_id),
            ("app.role_code", role_code),
            ("app.aal_level", aal_level),
            ("app.principal_sub", principal_sub),
            ("app.invitation_token_sha256", token_digest),
            ("app.invitation_email_hmac", email_digest),
        )
        for name, value in settings:
            cursor.execute("SELECT set_config(%s, %s, true);", (name, value))

    @staticmethod
    def _staff_context(
        cursor: Any,
        *,
        agency_id: str,
        role: str,
        aal_level: str,
        subject: str,
    ) -> None:
        agency = _validated_agency(agency_id)
        clean_subject = _validated_subject(subject)
        if role not in {"supervisor", "owner"} or aal_level not in {"AAL2", "AAL3"}:
            raise PermissionError("Resident invitations require a supervisor or Owner with MFA.")
        role_code = "platform_admin" if role == "owner" else "supervisor"
        ResidentInvitationStore._set_context(
            cursor,
            agency_id=agency,
            role_code=role_code,
            aal_level=aal_level,
            principal_sub=clean_subject,
        )

    def create(
        self,
        *,
        email: str,
        agency_id: str,
        created_by_subject: str,
        created_by_role: str,
        aal_level: str,
    ) -> dict[str, object]:
        email_digest = self._email_digest(email)
        agency = _validated_agency(agency_id)
        subject = _validated_subject(created_by_subject)
        invitation_id = uuid4()
        token = secrets.token_urlsafe(32)
        token_digest = self._token_digest(token)
        expires_at = datetime.now(UTC) + INVITATION_TTL

        with self._connect(self._database_url) as connection:
            with connection.cursor() as cursor:
                self._staff_context(
                    cursor,
                    agency_id=agency,
                    role=created_by_role,
                    aal_level=aal_level,
                    subject=subject,
                )
                cursor.execute(
                    """
                    SELECT pg_advisory_xact_lock(
                        hashtextextended('resident_upload_invitations:' || %s, 0)
                    );
                    """,
                    (agency,),
                )
                cursor.execute(
                    """
                    DELETE FROM resident_upload_invitations
                    WHERE agency_id = %s AND expires_at <= now();
                    """,
                    (agency,),
                )
                cursor.execute(
                    """
                    SELECT count(*)
                    FROM resident_upload_invitations
                    WHERE agency_id = %s
                      AND revoked_at IS NULL
                      AND expires_at > now();
                    """,
                    (agency,),
                )
                count_row = cursor.fetchone()
                if count_row is None:
                    raise RuntimeError("The count of active invitations returned no row.")
                if int(count_row[0]) >= MAX_ACTIVE_INVITATIONS_PER_AGENCY:
                    raise ValueError("This agency has reached its active invitation limit.")
                cursor.execute(
                    """
                    INSERT INTO resident_upload_invitations (
                        invitation_id, token_sha256, recipient_email_hmac,
                        agency_id, created_by_subject, expires_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING created_at, expires_at;
                    """,
                    (invitation_id, token_digest, email_digest, agency, subject, expires_at),
                )
                inserted = cursor.fetchone()
                if inserted is None:
                    raise RuntimeError("The new invitation row was not returned.")
                created_at, stored_expiry = inserted

        return {
            "invitation_id": str(invitation_id),
            "token": token,
            "created_at": created_at,
            "expires_at": stored_expiry,
        }

    def list_active(
        self,
        *,
        agency_id: str,
        role: str,
        aal_level: str,
        subject: str,
    ) -> list[dict[str, object]]:
        agency = _validated_agency(agency_id)
        with self._connect(self._database_url) as connection:
            with connection.cursor() as cursor:
                self._staff_context(
                    cursor,
                    agency_id=agency,
                    role=role,
                    aal_level=aal_level,
                    subject=subject,
                )
                cursor.execute(
                    """
                    DELETE FROM resident_upload_invitations
                    WHERE agency_id = %s AND expires_at <= now();
                    """,
                    (agency,),
                )
                cursor.execute(
                    """
                    SELECT invitation_id, created_at, expires_at
                    FROM resident_upload_invitations
                    WHERE agency_id = %s
                      AND revoked_at IS NULL
                      AND expires_at > now()
                    ORDER BY created_at DESC
                    LIMIT %s;
                    """,
                    (agency, MAX_ACTIVE_INVITATIONS_PER_AGENCY),
                )
                return [
                    {
                        "invitation_id": str(row[0]),
                        "created_at": row[1],
                        "expires_at": row[2],
                    }
                    for row in cursor.fetchall()
                ]

    def revoke(
        self,
        *,
        invitation_id: UUID,
        agency_id: str,
        role: str,
        aal_level: str,
        subject: str,
    ) -> bool:
        agency = _validated_agency(agency_id)
        with self._connect(self._database_url) as connection:
            with connection.cursor() as cursor:
                self._staff_context(
                    cursor,
                    agency_id=agency,
                    role=role,
                    aal_level=aal_level,
                    subject=subject,
                )
                cursor.execute(
                    """
                    UPDATE resident_upload_invitations
                    SET revoked_at = now(),
                        token_sha256 = NULL,
                        recipient_email_hmac = NULL
                    WHERE invitation_id = %s
                      AND agency_id = %s
                      AND revoked_at IS NULL
                      AND expires_at > now()
                    RETURNING invitation_id;
                    """,
                    (invitation_id, agency),
                )
                return cursor.fetchone() is not None

    def redeem(
        self,
        *,
        token: str,
        verified_email: str,
        subject: str,
    ) -> str | None:
        token_digest = self._token_digest(token)
        email_digest = self._email_digest(verified_email)
        clean_subject = _validated_subject(subject)
        with self._connect(self._database_url) as connection:
            with connection.cursor() as cursor:
                self._set_context(
                    cursor,
                    agency_id="",
                    role_code="applicant",
                    aal_level="AAL1",
                    principal_sub=clean_subject,
                    token_digest=token_digest,
                    email_digest=email_digest,
                )
                cursor.execute(
                    """
                    DELETE FROM resident_upload_invitations
                    WHERE token_sha256 = %s
                      AND recipient_email_hmac = %s
                      AND revoked_at IS NULL
                      AND expires_at > now()
                    RETURNING agency_id;
                    """,
                    (token_digest, email_digest),
                )
                row = cursor.fetchone()
                return str(row[0]) if row is not None else None


__all__ = [
    "INVITATION_TTL",
    "MAX_ACTIVE_INVITATIONS_PER_AGENCY",
    "ResidentInvitationStore",
    "normalize_resident_email",
]
