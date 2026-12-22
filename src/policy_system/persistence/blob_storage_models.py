from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field

StorageDomain = Literal["operational", "fti"]
AllowedUploadMime = Literal["application/pdf", "image/png", "image/jpeg", "image/webp"]

MAX_UPLOAD_BYTES_DEFAULT = 15 * 1024 * 1024  # 15 MiB hard ceiling
PUT_URL_TTL_SECONDS = 300  # 5 minutes per OPS-03
GET_URL_TTL_SECONDS = 120  # 2 minutes per OPS-03
DEFAULT_WORM_RETENTION_DAYS = 1095  # 3-year FNS Handbook 310 / IRS Pub. 1075 retention


class PresignedUploadTicket(BaseModel):
    """Short-lived SigV4 or HMAC-signed upload ticket pinned to bucket, key, MIME, SHA-256, and SSE-KMS."""

    ticket_id: str
    storage_domain: StorageDomain
    bucket: str
    object_key: str
    method: Literal["PUT"] = "PUT"
    upload_url: str
    expires_at: datetime
    ttl_seconds: int = PUT_URL_TTL_SECONDS
    expected_mime_type: AllowedUploadMime
    expected_sha256: str
    max_bytes: int = MAX_UPLOAD_BYTES_DEFAULT
    kms_key_arn: str
    kms_encryption_context: dict[str, str] = Field(default_factory=dict)
    required_headers: dict[str, str] = Field(default_factory=dict)
    worm_mode: Literal["COMPLIANCE"] = "COMPLIANCE"
    worm_retain_until: datetime


class PresignedDownloadTicket(BaseModel):
    """Short-lived review-queue viewport URL with Cache-Control: no-store and zero KMS headers on GET."""

    storage_domain: StorageDomain
    bucket: str
    object_key: str
    method: Literal["GET"] = "GET"
    download_url: str
    expires_at: datetime
    ttl_seconds: int = GET_URL_TTL_SECONDS
    response_headers: dict[str, str] = Field(
        default_factory=lambda: {"Cache-Control": "no-store, private"}
    )


class StoredObjectMetadata(BaseModel):
    storage_domain: StorageDomain
    bucket: str
    object_key: str
    byte_length: int
    mime_type: str
    sha256_digest: str
    etag: str
    kms_key_arn: str
    kms_encryption_context: dict[str, str]
    worm_mode: Literal["COMPLIANCE"] = "COMPLIANCE"
    worm_retain_until: datetime
    stored_at: datetime


class StorageUnavailableError(RuntimeError):
    """Raised when an object-storage action is unavailable or not safely configured."""


class ObjectStoragePort(Protocol):
    """Segregated presigned object storage port (operational proofs vs IRS Pub. 1075 FTI)."""

    def create_upload_ticket(
        self,
        *,
        agency_id: str,
        case_id: str,
        object_id: str,
        is_fti: bool,
        expected_mime_type: AllowedUploadMime,
        expected_sha256: str,
        irc_authority_code: str | None = None,
        max_bytes: int = MAX_UPLOAD_BYTES_DEFAULT,
        now_utc: datetime | None = None,
    ) -> PresignedUploadTicket: ...

    def create_download_ticket(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> PresignedDownloadTicket: ...

    def put_via_ticket(
        self,
        ticket: PresignedUploadTicket,
        raw_bytes: bytes,
        content_type: str,
        provided_headers: dict[str, str] | None = None,
        now_utc: datetime | None = None,
    ) -> StoredObjectMetadata: ...

    def get_via_ticket(
        self,
        ticket: PresignedDownloadTicket,
        now_utc: datetime | None = None,
    ) -> bytes: ...

    def head_object(self, *, is_fti: bool, object_key: str) -> StoredObjectMetadata | None: ...

    def delete_object(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> None: ...


def _validate_sha256_hex(digest: str) -> str:
    clean = digest.strip().lower()
    if len(clean) != 64 or any(ch not in "0123456789abcdef" for ch in clean):
        raise ValueError(f"Expected 64-character lowercase hex SHA-256 digest, got {digest!r}.")
    return clean


def _build_encryption_context(
    *,
    agency_id: str,
    case_id: str,
    storage_domain: StorageDomain,
    irc_authority_code: str | None,
) -> dict[str, str]:
    ctx: dict[str, str] = {
        "agency_id": agency_id,
        "case_id": case_id,
        "storage_domain": storage_domain,
    }
    if storage_domain == "fti":
        if irc_authority_code not in {"6103_l_7", "6103_l_21", "7216_vita"}:
            raise ValueError(
                "FTI uploads require explicit irc_authority_code in {'6103_l_7', '6103_l_21', '7216_vita'}."
            )
        ctx["irc_authority_code"] = irc_authority_code
    return ctx


def _aws_sigv4_sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _aws_sigv4_signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    k_date = _aws_sigv4_sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k_region = _aws_sigv4_sign(k_date, region)
    k_service = _aws_sigv4_sign(k_region, service)
    return _aws_sigv4_sign(k_service, "aws4_request")


_STATELESS_ENV_KEYS: tuple[str, ...] = (
    "K_SERVICE",
    "AWS_EXECUTION_ENV",
    "KUBERNETES_SERVICE_HOST",
    "CONTAINER_APP_NAME",
    "RENDER",
    "RAILWAY_ENVIRONMENT",
    "RAILWAY_PROJECT_ID",
)


def is_stateless_container_runtime() -> bool:
    """Detects stateless container runtimes, including Railway deployments."""
    if os.environ.get("POLICY_SYSTEM_STATELESS_RUNTIME", "").strip() == "1":
        return True
    return any(bool(os.environ.get(k, "").strip()) for k in _STATELESS_ENV_KEYS)


def _validate_upload_ticket_preconditions(
    *,
    ticket: PresignedUploadTicket,
    raw_bytes: bytes,
    content_type: str,
    provided_headers: dict[str, str] | None,
    now_utc: datetime,
    provider_label: str,
) -> str:
    if now_utc > ticket.expires_at:
        raise PermissionError(f"{provider_label} presigned PUT ticket has expired.")
    if content_type != ticket.expected_mime_type:
        raise ValueError(
            f"Content-Type {content_type!r} does not match pinned {ticket.expected_mime_type!r}."
        )
    if len(raw_bytes) > ticket.max_bytes:
        raise ValueError(f"Payload size {len(raw_bytes)} exceeds max_bytes {ticket.max_bytes}.")
    _verify_mime_magic_bytes(raw_bytes, content_type)
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if actual_sha != ticket.expected_sha256:
        raise ValueError(
            f"SHA-256 checksum mismatch: expected {ticket.expected_sha256}, got {actual_sha}."
        )
    if provided_headers is not None:
        for req_k, req_v in ticket.required_headers.items():
            if provided_headers.get(req_k) != req_v:
                raise PermissionError(
                    f"Missing or mismatched signed {provider_label} header {req_k!r}."
                )
    return actual_sha


def _verify_mime_magic_bytes(raw_bytes: bytes, expected_mime: str) -> None:
    if len(raw_bytes) == 0:
        raise ValueError("Uploaded object payload is empty (0 bytes).")
    if expected_mime == "application/pdf" and not raw_bytes.startswith(b"%PDF-"):
        raise ValueError("MIME magic-byte mismatch: payload does not start with %PDF-.")
    if expected_mime == "image/png" and not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("MIME magic-byte mismatch: payload does not match PNG signature.")
    if expected_mime == "image/jpeg" and not raw_bytes.startswith(b"\xff\xd8\xff"):
        raise ValueError("MIME magic-byte mismatch: payload does not match JPEG signature.")
    if expected_mime == "image/webp" and not (
        len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"
    ):
        raise ValueError("MIME magic-byte mismatch: payload does not match RIFF/WEBP signature.")


