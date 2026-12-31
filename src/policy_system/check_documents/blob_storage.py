from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import tempfile
import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, NoReturn, cast

import httpx

from policy_system.check_documents.blob_storage_gcs import GcsKmsPresignedStorageAdapter
from policy_system.check_documents.blob_storage_models import (
    _STATELESS_ENV_KEYS,
    DEFAULT_WORM_RETENTION_DAYS,
    GET_URL_TTL_SECONDS,
    MAX_UPLOAD_BYTES_DEFAULT,
    PUT_URL_TTL_SECONDS,
    AllowedUploadMime,
    ObjectStoragePort,
    PresignedDownloadTicket,
    PresignedUploadTicket,
    StorageDomain,
    StorageUnavailableError,
    StoredObjectMetadata,
    _aws_sigv4_sign,
    _aws_sigv4_signing_key,
    _build_encryption_context,
    _validate_sha256_hex,
    _validate_upload_ticket_preconditions,
    _verify_mime_magic_bytes,
    is_stateless_container_runtime,
)

logger = logging.getLogger(__name__)


class UnavailableObjectStorageAdapter:
    """Prevents document writes when a stateless runtime has no verified storage backend."""

    @staticmethod
    def _unavailable() -> NoReturn:
        raise StorageUnavailableError("Document storage is not configured.")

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
    ) -> PresignedUploadTicket:
        self._unavailable()

    def create_download_ticket(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> PresignedDownloadTicket:
        self._unavailable()

    def put_via_ticket(
        self,
        ticket: PresignedUploadTicket,
        raw_bytes: bytes,
        content_type: str,
        provided_headers: dict[str, str] | None = None,
        now_utc: datetime | None = None,
    ) -> StoredObjectMetadata:
        self._unavailable()

    def get_via_ticket(
        self,
        ticket: PresignedDownloadTicket,
        now_utc: datetime | None = None,
    ) -> bytes:
        self._unavailable()

    def head_object(self, *, is_fti: bool, object_key: str) -> StoredObjectMetadata | None:
        self._unavailable()

    def delete_object(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> None:
        self._unavailable()


class S3KmsPresignedStorageAdapter:
    """
    AWS Signature Version 4 S3-compatible
    presigned URL generator and live httpx wire adapter enforcing segregated operational vs FTI
    buckets, customer-managed FIPS 140-3 SSE-KMS keys, encryption-context AAD binding, and
    S3 Object Lock (WORM). Configure only providers that support those controls.
    """

    def __init__(
        self,
        *,
        operational_bucket: str | None = None,
        fti_bucket: str | None = None,
        operational_kms_key_arn: str | None = None,
        fti_kms_key_arn: str | None = None,
        region: str | None = None,
        endpoint_url: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        session_token: str | None = None,
        worm_retention_days: int = DEFAULT_WORM_RETENTION_DAYS,
        http_client: httpx.Client | None = None,
        live_http: bool | None = None,
    ) -> None:
        self.operational_bucket = (
            operational_bucket or os.environ.get("BUCKET_OPERATIONAL_PROOFS", "")
        ).strip()
        self.fti_bucket = (fti_bucket or os.environ.get("BUCKET_FTI_TAX_DOCS", "")).strip() or None
        if not self.operational_bucket:
            raise RuntimeError("BUCKET_OPERATIONAL_PROOFS must be configured.")
        if self.fti_bucket and self.operational_bucket == self.fti_bucket:
            raise ValueError("BUCKET_OPERATIONAL_PROOFS and BUCKET_FTI_TAX_DOCS must be segregated.")
        self.operational_kms_key_arn = (
            operational_kms_key_arn or os.environ.get("KMS_KEY_OPERATIONAL_ARN", "")
        ).strip()
        self.fti_kms_key_arn = (
            fti_kms_key_arn or os.environ.get("KMS_KEY_FTI_ARN", "")
        ).strip() or None
        if not self.operational_kms_key_arn:
            raise RuntimeError("KMS_KEY_OPERATIONAL_ARN must be configured.")
        if self.fti_kms_key_arn and self.operational_kms_key_arn == self.fti_kms_key_arn:
            raise ValueError("Operational and FTI KMS customer-managed keys must be distinct.")
        self.region = (
            region
            or os.environ.get("AWS_REGION", "")
            or os.environ.get("AWS_DEFAULT_REGION", "")
        ).strip()
        if not self.region:
            raise RuntimeError("AWS_REGION or AWS_DEFAULT_REGION must be configured.")
        raw_ep = (endpoint_url or os.environ.get("S3_ENDPOINT_URL", "")).strip().rstrip("/")
        self.endpoint_url: str | None = raw_ep or None
        self.live_http = (
            (
                is_stateless_container_runtime()
                or os.environ.get("S3_LIVE_HTTP", "").strip() == "1"
                or http_client is not None
            )
            if live_http is None
            else live_http
        )
        self._access_key = (access_key_id or os.environ.get("AWS_ACCESS_KEY_ID", "")).strip()
        self._secret_key = (secret_access_key or os.environ.get("AWS_SECRET_ACCESS_KEY", "")).strip()
        self._session_token = (
            session_token
            if session_token is not None
            else (os.environ.get("AWS_SESSION_TOKEN", "").strip() or None)
        )
        if not self._access_key or not self._secret_key:
            raise RuntimeError(
                "S3 signing requires AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY."
            )
        self._worm_days = worm_retention_days
        self._http_client = http_client
        self._in_memory_mirror: dict[tuple[str, str], tuple[bytes, StoredObjectMetadata]] = {}

    def _client(self) -> httpx.Client:
        if self._http_client is None:
            self._http_client = httpx.Client(timeout=20.0)
        return self._http_client

    def _select_target(self, is_fti: bool) -> tuple[StorageDomain, str, str]:
        if is_fti:
            if not os.environ.get("FTI_DATABASE_URL", "").strip():
                raise StorageUnavailableError(
                    "FTI storage is disabled until a separate FTI database is configured."
                )
            if not self.fti_bucket or not self.fti_kms_key_arn:
                raise StorageUnavailableError("FTI object storage is not configured.")
            return "fti", self.fti_bucket, self.fti_kms_key_arn
        return "operational", self.operational_bucket, self.operational_kms_key_arn

    def _resolve_s3_target_url(self, bucket: str, object_key: str) -> tuple[str, str, str]:
        encoded_key = "/".join(urllib.parse.quote(seg, safe="") for seg in object_key.split("/"))
        if self.endpoint_url:
            parsed = urllib.parse.urlsplit(self.endpoint_url)
            scheme = parsed.scheme or "https"
            host = parsed.netloc
            prefix = parsed.path.rstrip("/")
            canonical_uri = f"{prefix}/{urllib.parse.quote(bucket, safe='')}/{encoded_key}"
            return scheme, host, canonical_uri
        host = f"{bucket}.s3.{self.region}.amazonaws.com"
        return "https", host, f"/{encoded_key}"

    def _presign_sigv4_url(
        self,
        *,
        method: Literal["PUT", "GET", "HEAD", "DELETE"],
        bucket: str,
        object_key: str,
        ttl_seconds: int,
        signed_headers: dict[str, str],
        extra_query: dict[str, str],
        now_utc: datetime,
    ) -> str:
        amz_date = now_utc.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now_utc.strftime("%Y%m%d")
        scheme, host, canonical_uri = self._resolve_s3_target_url(bucket, object_key)
        hdr_map = {"host": host, **{k.lower(): v.strip() for k, v in signed_headers.items()}}
        sorted_hdr_keys = sorted(hdr_map.keys())
        signed_headers_str = ";".join(sorted_hdr_keys)
        canonical_headers = "".join(f"{k}:{hdr_map[k]}\n" for k in sorted_hdr_keys)

        credential_scope = f"{date_stamp}/{self.region}/s3/aws4_request"
        query_params: dict[str, str] = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self._access_key}/{credential_scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(ttl_seconds),
            "X-Amz-SignedHeaders": signed_headers_str,
            **extra_query,
        }
        if self._session_token:
            query_params["X-Amz-Security-Token"] = self._session_token
        canonical_qs = "&".join(
            f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(query_params[k], safe='')}"
            for k in sorted(query_params.keys())
        )
        canonical_request = "\n".join(
            [
                method,
                canonical_uri,
                canonical_qs,
                canonical_headers,
                signed_headers_str,
                "UNSIGNED-PAYLOAD",
            ]
        )
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                credential_scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signing_key = _aws_sigv4_signing_key(self._secret_key, date_stamp, self.region, "s3")
        signature = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{scheme}://{host}{canonical_uri}?{canonical_qs}&X-Amz-Signature={signature}"

    def verify_sigv4_url_signature(
        self,
        *,
        url: str,
        method: Literal["PUT", "GET", "HEAD", "DELETE"],
        signed_headers: dict[str, str] | None = None,
    ) -> bool:
        split = urllib.parse.urlsplit(url)
        q_pairs = urllib.parse.parse_qsl(split.query, keep_blank_values=True)
        q_map = dict(q_pairs)
        given_sig = q_map.pop("X-Amz-Signature", "")
        if not given_sig or q_map.get("X-Amz-Algorithm") != "AWS4-HMAC-SHA256":
            return False
        amz_date = q_map.get("X-Amz-Date", "")
        cred = q_map.get("X-Amz-Credential", "")
        if len(amz_date) < 8 or "/" not in cred:
            return False
        date_stamp = amz_date[:8]
        credential_scope = "/".join(cred.split("/")[1:])
        hdr_map = {"host": split.netloc, **{k.lower(): v.strip() for k, v in (signed_headers or {}).items()}}
        sorted_hdr_keys = sorted(hdr_map.keys())
        signed_headers_str = ";".join(sorted_hdr_keys)
        if signed_headers_str != q_map.get("X-Amz-SignedHeaders", ""):
            return False
        canonical_headers = "".join(f"{k}:{hdr_map[k]}\n" for k in sorted_hdr_keys)
        canonical_qs = "&".join(
            f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(q_map[k], safe='')}"
            for k in sorted(q_map.keys())
        )
        canonical_request = "\n".join(
            [
                method,
                split.path,
                canonical_qs,
                canonical_headers,
                signed_headers_str,
                "UNSIGNED-PAYLOAD",
            ]
        )
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                credential_scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        signing_key = _aws_sigv4_signing_key(self._secret_key, date_stamp, self.region, "s3")
        expected_sig = hmac.new(signing_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(given_sig, expected_sig)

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
    ) -> PresignedUploadTicket:
        if max_bytes <= 0 or max_bytes > MAX_UPLOAD_BYTES_DEFAULT:
            raise ValueError(f"max_bytes must be between 1 and {MAX_UPLOAD_BYTES_DEFAULT}.")
        clean_sha = _validate_sha256_hex(expected_sha256)
        now = now_utc or datetime.now(UTC)
        domain, bucket, kms_arn = self._select_target(is_fti)
        enc_ctx = _build_encryption_context(
            agency_id=agency_id,
            case_id=case_id,
            storage_domain=domain,
            irc_authority_code=irc_authority_code,
        )
        enc_ctx_b64 = base64.b64encode(
            json.dumps(enc_ctx, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        retain_until = now + timedelta(days=self._worm_days)
        object_key = f"{agency_id}/{domain}/{case_id}/{object_id}"
        sha_b64 = base64.b64encode(bytes.fromhex(clean_sha)).decode("ascii")

        req_headers = {
            "Content-Type": expected_mime_type,
            "x-amz-checksum-sha256": sha_b64,
            "x-amz-server-side-encryption": "aws:kms",
            "x-amz-server-side-encryption-aws-kms-key-id": kms_arn,
            "x-amz-server-side-encryption-context": enc_ctx_b64,
            "x-amz-object-lock-mode": "COMPLIANCE",
            "x-amz-object-lock-retain-until-date": retain_until.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        url = self._presign_sigv4_url(
            method="PUT",
            bucket=bucket,
            object_key=object_key,
            ttl_seconds=PUT_URL_TTL_SECONDS,
            signed_headers=req_headers,
            extra_query={},
            now_utc=now,
        )
        return PresignedUploadTicket(
            ticket_id=f"up-{object_id}",
            storage_domain=domain,
            bucket=bucket,
            object_key=object_key,
            upload_url=url,
            expires_at=now + timedelta(seconds=PUT_URL_TTL_SECONDS),
            ttl_seconds=PUT_URL_TTL_SECONDS,
            expected_mime_type=expected_mime_type,
            expected_sha256=clean_sha,
            max_bytes=max_bytes,
            kms_key_arn=kms_arn,
            kms_encryption_context=enc_ctx,
            required_headers=req_headers,
            worm_mode="COMPLIANCE",
            worm_retain_until=retain_until,
        )

    def create_download_ticket(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> PresignedDownloadTicket:
        now = now_utc or datetime.now(UTC)
        domain, bucket, _ = self._select_target(is_fti)
        url = self._presign_sigv4_url(
            method="GET",
            bucket=bucket,
            object_key=object_key,
            ttl_seconds=GET_URL_TTL_SECONDS,
            signed_headers={},
            extra_query={"response-cache-control": "no-store, private"},
            now_utc=now,
        )
        return PresignedDownloadTicket(
            storage_domain=domain,
            bucket=bucket,
            object_key=object_key,
            download_url=url,
            expires_at=now + timedelta(seconds=GET_URL_TTL_SECONDS),
            ttl_seconds=GET_URL_TTL_SECONDS,
            response_headers={"Cache-Control": "no-store, private"},
        )

    def put_via_ticket(
        self,
        ticket: PresignedUploadTicket,
        raw_bytes: bytes,
        content_type: str,
        provided_headers: dict[str, str] | None = None,
        now_utc: datetime | None = None,
    ) -> StoredObjectMetadata:
        now = now_utc or datetime.now(UTC)
        actual_sha = _validate_upload_ticket_preconditions(
            ticket=ticket,
            raw_bytes=raw_bytes,
            content_type=content_type,
            provided_headers=provided_headers,
            now_utc=now,
            provider_label="SSE-KMS/WORM",
        )
        existing = self.head_object(
            is_fti=(ticket.storage_domain == "fti"),
            object_key=ticket.object_key,
        )
        if existing is not None and now < existing.worm_retain_until:
            raise PermissionError(
                f"WORM Object Lock COMPLIANCE active on {ticket.object_key} until {existing.worm_retain_until.isoformat()}."
            )
        # S3 gives a single-part upload an ETag that is the MD5 of the bytes, so the offline
        # ETag copies that format. Integrity is checked with sha256_digest, never with this.
        etag = f'"{hashlib.md5(raw_bytes, usedforsecurity=False).hexdigest()}"'
        if self.live_http:
            send_headers = dict(provided_headers or ticket.required_headers)
            resp = self._client().put(ticket.upload_url, content=raw_bytes, headers=send_headers)
            if resp.status_code not in (200, 201):
                raise RuntimeError(
                    f"S3 PUT upload failed with HTTP {resp.status_code}: {resp.text[:200]}"
                )
            etag = resp.headers.get("etag", etag)
        meta = StoredObjectMetadata(
            storage_domain=ticket.storage_domain,
            bucket=ticket.bucket,
            object_key=ticket.object_key,
            byte_length=len(raw_bytes),
            mime_type=content_type,
            sha256_digest=actual_sha,
            etag=etag,
            kms_key_arn=ticket.kms_key_arn,
            kms_encryption_context=dict(ticket.kms_encryption_context),
            worm_mode="COMPLIANCE",
            worm_retain_until=ticket.worm_retain_until,
            stored_at=now,
        )
        if not self.live_http:
            self._in_memory_mirror[(ticket.bucket, ticket.object_key)] = (bytes(raw_bytes), meta)
        return meta

    def get_via_ticket(
        self,
        ticket: PresignedDownloadTicket,
        now_utc: datetime | None = None,
    ) -> bytes:
        now = now_utc or datetime.now(UTC)
        if now > ticket.expires_at:
            raise PermissionError("Presigned GET review ticket has expired.")
        if self.live_http:
            resp = self._client().get(ticket.download_url)
            if resp.status_code == 404:
                raise FileNotFoundError(f"Object not found: {ticket.bucket}/{ticket.object_key}")
            if resp.status_code != 200:
                raise RuntimeError(f"S3 GET download failed with HTTP {resp.status_code}.")
            return resp.content
        slot = (ticket.bucket, ticket.object_key)
        if slot not in self._in_memory_mirror:
            raise FileNotFoundError(f"Object not found: {ticket.bucket}/{ticket.object_key}")
        return self._in_memory_mirror[slot][0]

    def head_object(self, *, is_fti: bool, object_key: str) -> StoredObjectMetadata | None:
        domain, bucket, kms_arn = self._select_target(is_fti)
        if self.live_http:
            now = datetime.now(UTC)
            head_url = self._presign_sigv4_url(
                method="HEAD",
                bucket=bucket,
                object_key=object_key,
                ttl_seconds=GET_URL_TTL_SECONDS,
                signed_headers={},
                extra_query={},
                now_utc=now,
            )
            resp = self._client().head(head_url)
            if resp.status_code == 404:
                return None
            if resp.status_code != 200:
                raise RuntimeError(f"S3 HEAD request failed with HTTP {resp.status_code}.")
            hdrs = resp.headers
            worm_raw = hdrs.get("x-amz-object-lock-retain-until-date")
            worm_dt = (
                datetime.fromisoformat(worm_raw.replace("Z", "+00:00"))
                if worm_raw
                else now + timedelta(days=self._worm_days)
            )
            enc_ctx_raw = hdrs.get("x-amz-server-side-encryption-context", "")
            enc_ctx: dict[str, str] = {}
            if enc_ctx_raw:
                enc_ctx = cast(
                    dict[str, str],
                    json.loads(base64.b64decode(enc_ctx_raw.encode("ascii")).decode("utf-8")),
                )
            sha_b64 = hdrs.get("x-amz-checksum-sha256", "")
            sha_hex = base64.b64decode(sha_b64).hex() if sha_b64 else ("0" * 64)
            return StoredObjectMetadata(
                storage_domain=domain,
                bucket=bucket,
                object_key=object_key,
                byte_length=int(hdrs.get("content-length", "0")),
                mime_type=hdrs.get("content-type", "application/octet-stream"),
                sha256_digest=sha_hex,
                etag=hdrs.get("etag", '""'),
                kms_key_arn=hdrs.get("x-amz-server-side-encryption-aws-kms-key-id", kms_arn),
                kms_encryption_context=enc_ctx,
                worm_mode="COMPLIANCE",
                worm_retain_until=worm_dt,
                stored_at=now,
            )
        hit = self._in_memory_mirror.get((bucket, object_key))
        return hit[1] if hit is not None else None

    def delete_object(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> None:
        now = now_utc or datetime.now(UTC)
        _, bucket, _ = self._select_target(is_fti)
        meta = self.head_object(is_fti=is_fti, object_key=object_key)
        if meta is None:
            return
        if now < meta.worm_retain_until:
            raise PermissionError(
                f"WORM Object Lock COMPLIANCE prohibits deleting {object_key} before {meta.worm_retain_until.isoformat()}."
            )
        if self.live_http:
            del_url = self._presign_sigv4_url(
                method="DELETE",
                bucket=bucket,
                object_key=object_key,
                ttl_seconds=GET_URL_TTL_SECONDS,
                signed_headers={},
                extra_query={},
                now_utc=now,
            )
            resp = self._client().delete(del_url)
            if resp.status_code not in (200, 204, 404):
                raise RuntimeError(f"S3 DELETE request failed with HTTP {resp.status_code}.")
            return
        self._in_memory_mirror.pop((bucket, object_key), None)


class LocalSignedFilesystemStorageAdapter:
    """
    Offline local-filesystem adapter implementing the exact ObjectStoragePort contract
    with segregated `operational/` vs `fti/` directories, HMAC-SHA256 signed URLs,
    SSE-KMS envelope sidecars, and WORM retention enforcement.
    """

    def __init__(
        self,
        root_dir: Path | None = None,
        signing_secret: str | None = None,
        worm_retention_days: int = DEFAULT_WORM_RETENTION_DAYS,
    ) -> None:
        base = root_dir or Path(tempfile.mkdtemp(prefix="policy_v3_2_storage_"))
        self.root_dir = base
        (self.root_dir / "operational").mkdir(parents=True, exist_ok=True)
        (self.root_dir / "fti").mkdir(parents=True, exist_ok=True)
        self._secret = (
            signing_secret or os.environ.get("POLICY_STORAGE_HMAC_SECRET", "")
        ).encode("utf-8") or secrets.token_bytes(32)
        self._worm_days = worm_retention_days

    def _sign_token(self, payload: str) -> str:
        return hmac.new(self._secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def _paths_for(self, domain: StorageDomain, object_key: str) -> tuple[Path, Path]:
        safe_rel = Path(*[seg for seg in object_key.split("/") if seg and seg not in {".", ".."}])
        blob_path = self.root_dir / domain / safe_rel
        meta_path = blob_path.with_name(blob_path.name + ".meta.json")
        return blob_path, meta_path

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
    ) -> PresignedUploadTicket:
        if max_bytes <= 0 or max_bytes > MAX_UPLOAD_BYTES_DEFAULT:
            raise ValueError(f"max_bytes must be between 1 and {MAX_UPLOAD_BYTES_DEFAULT}.")
        clean_sha = _validate_sha256_hex(expected_sha256)
        now = now_utc or datetime.now(UTC)
        exp = now + timedelta(seconds=PUT_URL_TTL_SECONDS)
        retain_until = now + timedelta(days=self._worm_days)
        domain: StorageDomain = "fti" if is_fti else "operational"
        bucket = f"local-{domain}-vault"
        kms_arn = (
            "arn:local:kms:fti-agency-cmk" if is_fti else "arn:local:kms:operational-cmk"
        )
        enc_ctx = _build_encryption_context(
            agency_id=agency_id,
            case_id=case_id,
            storage_domain=domain,
            irc_authority_code=irc_authority_code,
        )
        enc_ctx_b64 = base64.b64encode(
            json.dumps(enc_ctx, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).decode("ascii")
        object_key = f"{agency_id}/{domain}/{case_id}/{object_id}"
        canonical = f"PUT|{bucket}|{object_key}|{expected_mime_type}|{clean_sha}|{int(exp.timestamp())}|{kms_arn}"
        sig = self._sign_token(canonical)
        req_headers = {
            "Content-Type": expected_mime_type,
            "x-amz-checksum-sha256": base64.b64encode(bytes.fromhex(clean_sha)).decode("ascii"),
            "x-amz-server-side-encryption": "aws:kms",
            "x-amz-server-side-encryption-aws-kms-key-id": kms_arn,
            "x-amz-server-side-encryption-context": enc_ctx_b64,
            "x-amz-object-lock-mode": "COMPLIANCE",
            "x-amz-object-lock-retain-until-date": retain_until.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        return PresignedUploadTicket(
            ticket_id=f"local-up-{object_id}",
            storage_domain=domain,
            bucket=bucket,
            object_key=object_key,
            upload_url=f"/api/v1/storage/local-put/{domain}/{object_key}?exp={int(exp.timestamp())}&sig={sig}",
            expires_at=exp,
            ttl_seconds=PUT_URL_TTL_SECONDS,
            expected_mime_type=expected_mime_type,
            expected_sha256=clean_sha,
            max_bytes=max_bytes,
            kms_key_arn=kms_arn,
            kms_encryption_context=enc_ctx,
            required_headers=req_headers,
            worm_mode="COMPLIANCE",
            worm_retain_until=retain_until,
        )

    def create_download_ticket(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> PresignedDownloadTicket:
        now = now_utc or datetime.now(UTC)
        exp = now + timedelta(seconds=GET_URL_TTL_SECONDS)
        domain: StorageDomain = "fti" if is_fti else "operational"
        bucket = f"local-{domain}-vault"
        canonical = f"GET|{bucket}|{object_key}|{int(exp.timestamp())}"
        sig = self._sign_token(canonical)
        return PresignedDownloadTicket(
            storage_domain=domain,
            bucket=bucket,
            object_key=object_key,
            download_url=f"/api/v1/storage/local-get/{domain}/{object_key}?exp={int(exp.timestamp())}&sig={sig}",
            expires_at=exp,
            ttl_seconds=GET_URL_TTL_SECONDS,
            response_headers={"Cache-Control": "no-store, private"},
        )

    def put_via_ticket(
        self,
        ticket: PresignedUploadTicket,
        raw_bytes: bytes,
        content_type: str,
        provided_headers: dict[str, str] | None = None,
        now_utc: datetime | None = None,
    ) -> StoredObjectMetadata:
        now = now_utc or datetime.now(UTC)
        if now > ticket.expires_at:
            raise PermissionError("Local presigned PUT ticket has expired.")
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
                    raise PermissionError(f"Missing or mismatched signed header {req_k!r}.")

        blob_path, meta_path = self._paths_for(ticket.storage_domain, ticket.object_key)
        if meta_path.exists():
            existing = StoredObjectMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
            if now < existing.worm_retain_until:
                raise PermissionError(
                    f"WORM Object Lock COMPLIANCE active on {ticket.object_key} until {existing.worm_retain_until.isoformat()}."
                )
        blob_path.parent.mkdir(parents=True, exist_ok=True)
        blob_path.write_bytes(raw_bytes)
        meta = StoredObjectMetadata(
            storage_domain=ticket.storage_domain,
            bucket=ticket.bucket,
            object_key=ticket.object_key,
            byte_length=len(raw_bytes),
            mime_type=content_type,
            sha256_digest=actual_sha,
            # Same S3-style MD5 ETag as above; sha256_digest is the integrity check.
            etag=f'"{hashlib.md5(raw_bytes, usedforsecurity=False).hexdigest()}"',
            kms_key_arn=ticket.kms_key_arn,
            kms_encryption_context=dict(ticket.kms_encryption_context),
            worm_mode="COMPLIANCE",
            worm_retain_until=ticket.worm_retain_until,
            stored_at=now,
        )
        meta_path.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
        return meta

    def get_via_ticket(
        self,
        ticket: PresignedDownloadTicket,
        now_utc: datetime | None = None,
    ) -> bytes:
        now = now_utc or datetime.now(UTC)
        if now > ticket.expires_at:
            raise PermissionError("Local presigned GET review ticket has expired.")
        blob_path, _ = self._paths_for(ticket.storage_domain, ticket.object_key)
        if not blob_path.exists():
            raise FileNotFoundError(f"Stored object not found: {ticket.object_key}")
        return blob_path.read_bytes()

    def head_object(self, *, is_fti: bool, object_key: str) -> StoredObjectMetadata | None:
        domain: StorageDomain = "fti" if is_fti else "operational"
        _, meta_path = self._paths_for(domain, object_key)
        if not meta_path.exists():
            return None
        return StoredObjectMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))

    def delete_object(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> None:
        now = now_utc or datetime.now(UTC)
        domain: StorageDomain = "fti" if is_fti else "operational"
        blob_path, meta_path = self._paths_for(domain, object_key)
        if not meta_path.exists():
            return
        meta = StoredObjectMetadata.model_validate_json(meta_path.read_text(encoding="utf-8"))
        if now < meta.worm_retain_until:
            raise PermissionError(
                f"WORM Object Lock COMPLIANCE prohibits deleting {object_key} before {meta.worm_retain_until.isoformat()}."
            )
        if blob_path.exists():
            blob_path.unlink()
        meta_path.unlink()



def build_object_storage_from_env() -> ObjectStoragePort:
    """
    Selects the active ObjectStoragePort backend ('s3', 'gcs', or 'local'):
    - 's3' when POLICY_SYSTEM_STORAGE_BACKEND=s3 or S3_ENDPOINT_URL / BUCKET_OPERATIONAL_PROOFS is set
    - 'gcs' when POLICY_SYSTEM_STORAGE_BACKEND=gcs or GCS_BUCKET_OPERATIONAL_PROOFS / K_SERVICE is set
    - 'local' for local developer runs; stateless runtimes without configured cloud storage receive
      an unavailable adapter rather than ephemeral local storage.
    """
    explicit = os.environ.get("POLICY_SYSTEM_STORAGE_BACKEND", "").strip().lower()
    stateless = is_stateless_container_runtime()
    has_s3 = bool(
        os.environ.get("BUCKET_OPERATIONAL_PROOFS", "").strip()
        or os.environ.get("S3_ENDPOINT_URL", "").strip()
    )
    has_gcs = bool(
        os.environ.get("GCS_BUCKET_OPERATIONAL_PROOFS", "").strip()
        or os.environ.get("K_SERVICE", "").strip()
    )

    if explicit:
        backend = explicit
    elif has_s3 and not has_gcs:
        backend = "s3"
    elif has_gcs:
        backend = "gcs"
    else:
        backend = "local"

    if backend == "s3":
        s3_required_names = (
            "BUCKET_OPERATIONAL_PROOFS",
            "KMS_KEY_OPERATIONAL_ARN",
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
        )
        missing = [name for name in s3_required_names if not os.environ.get(name, "").strip()]
        if not (
            os.environ.get("AWS_REGION", "").strip()
            or os.environ.get("AWS_DEFAULT_REGION", "").strip()
        ):
            missing.append("AWS_REGION or AWS_DEFAULT_REGION")
        if missing:
            if stateless:
                logger.error(
                    "object_storage_configuration_missing",
                    extra={"operation": "build_object_storage", "backend": "s3", "missing": missing},
                )
                return UnavailableObjectStorageAdapter()
            raise RuntimeError(f"S3 storage requires explicit configuration: {', '.join(missing)}.")
        return S3KmsPresignedStorageAdapter()
    if backend == "gcs":
        gcs_required_names = (
            "GCS_BUCKET_OPERATIONAL_PROOFS",
            "GCS_KMS_KEY_OPERATIONAL",
            "GCS_SERVICE_ACCOUNT_EMAIL",
        )
        missing = [name for name in gcs_required_names if not os.environ.get(name, "").strip()]
        if missing:
            if stateless:
                logger.error(
                    "object_storage_configuration_missing",
                    extra={"operation": "build_object_storage", "backend": "gcs", "missing": missing},
                )
                return UnavailableObjectStorageAdapter()
            raise RuntimeError(f"GCS storage requires explicit configuration: {', '.join(missing)}.")
        return GcsKmsPresignedStorageAdapter()
    if backend == "local":
        if stateless:
            if explicit:
                raise RuntimeError(
                    "Ephemeral local filesystem storage is disabled in stateless container runtimes."
                )
            logger.error(
                "object_storage_configuration_missing",
                extra={"operation": "build_object_storage", "backend": "local", "missing": ["S3 or GCS storage configuration"]},
            )
            return UnavailableObjectStorageAdapter()
        return LocalSignedFilesystemStorageAdapter()
    raise ValueError(
        f"Unsupported POLICY_SYSTEM_STORAGE_BACKEND={backend!r}; expected 's3', 'gcs', or 'local'."
    )


__all__ = [
    "AllowedUploadMime",
    "DEFAULT_WORM_RETENTION_DAYS",
    "GET_URL_TTL_SECONDS",
    "GcsKmsPresignedStorageAdapter",
    "LocalSignedFilesystemStorageAdapter",
    "MAX_UPLOAD_BYTES_DEFAULT",
    "ObjectStoragePort",
    "PUT_URL_TTL_SECONDS",
    "PresignedDownloadTicket",
    "PresignedUploadTicket",
    "S3KmsPresignedStorageAdapter",
    "StorageDomain",
    "StoredObjectMetadata",
    "StorageUnavailableError",
    "UnavailableObjectStorageAdapter",
    "_STATELESS_ENV_KEYS",
    "_aws_sigv4_sign",
    "_aws_sigv4_signing_key",
    "_build_encryption_context",
    "_validate_sha256_hex",
    "_validate_upload_ticket_preconditions",
    "_verify_mime_magic_bytes",
    "build_object_storage_from_env",
    "is_stateless_container_runtime",
]
