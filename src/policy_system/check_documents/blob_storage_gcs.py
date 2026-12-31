from __future__ import annotations

import base64
import hashlib
import json
import os
import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, cast

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from policy_system.check_documents.blob_storage_models import (
    DEFAULT_WORM_RETENTION_DAYS,
    GET_URL_TTL_SECONDS,
    MAX_UPLOAD_BYTES_DEFAULT,
    PUT_URL_TTL_SECONDS,
    AllowedUploadMime,
    PresignedDownloadTicket,
    PresignedUploadTicket,
    StorageDomain,
    StorageUnavailableError,
    StoredObjectMetadata,
    _build_encryption_context,
    _validate_sha256_hex,
    _validate_upload_ticket_preconditions,
)


class GcsKmsPresignedStorageAdapter:
    """
    Google Cloud Storage V4 signed-URL adapter (GOOG4-RSA-SHA256) enforcing segregated
    operational vs FTI buckets, distinct Cloud KMS CMEK keys, SHA-256 content pinning,
    Bucket Lock (WORM) retention, and stateless HTTP or IAM signBlob execution on Cloud Run.
    """

    def __init__(
        self,
        *,
        operational_bucket: str | None = None,
        fti_bucket: str | None = None,
        operational_kms_key_name: str | None = None,
        fti_kms_key_name: str | None = None,
        service_account_email: str | None = None,
        rsa_private_key_pem: str | bytes | None = None,
        use_iam_signblob: bool | None = None,
        live_http: bool | None = None,
        http_client: httpx.Client | None = None,
        worm_retention_days: int = DEFAULT_WORM_RETENTION_DAYS,
    ) -> None:
        self.operational_bucket = (
            operational_bucket or os.environ.get("GCS_BUCKET_OPERATIONAL_PROOFS", "")
        ).strip()
        self.fti_bucket = (fti_bucket or os.environ.get("GCS_BUCKET_FTI_TAX_DOCS", "")).strip() or None
        if not self.operational_bucket:
            raise RuntimeError("GCS_BUCKET_OPERATIONAL_PROOFS must be configured.")
        if self.fti_bucket and self.operational_bucket == self.fti_bucket:
            raise ValueError(
                "GCS_BUCKET_OPERATIONAL_PROOFS and GCS_BUCKET_FTI_TAX_DOCS must be segregated."
            )
        self.operational_kms_key_name = (
            operational_kms_key_name or os.environ.get("GCS_KMS_KEY_OPERATIONAL", "")
        ).strip()
        self.fti_kms_key_name = (
            fti_kms_key_name or os.environ.get("GCS_KMS_KEY_FTI", "")
        ).strip() or None
        if not self.operational_kms_key_name:
            raise RuntimeError("GCS_KMS_KEY_OPERATIONAL must be configured.")
        if self.fti_kms_key_name and self.operational_kms_key_name == self.fti_kms_key_name:
            raise ValueError("Operational and FTI Cloud KMS keys must be distinct.")
        self.service_account_email = (
            service_account_email or os.environ.get("GCS_SERVICE_ACCOUNT_EMAIL", "")
        ).strip()
        self._worm_days = worm_retention_days
        self._http_client = http_client

        on_cloud_run = bool(os.environ.get("K_SERVICE", "").strip())
        self.live_http = (
            (on_cloud_run or os.environ.get("GCS_LIVE_HTTP", "").strip() == "1" or http_client is not None)
            if live_http is None
            else live_http
        )

        pem_bytes: bytes | None = None
        if rsa_private_key_pem is not None:
            pem_bytes = (
                rsa_private_key_pem.encode("utf-8")
                if isinstance(rsa_private_key_pem, str)
                else rsa_private_key_pem
            )
        elif os.environ.get("GCS_SERVICE_ACCOUNT_PRIVATE_KEY_PEM", "").strip():
            raw_env_pem = os.environ["GCS_SERVICE_ACCOUNT_PRIVATE_KEY_PEM"].replace("\\n", "\n")
            pem_bytes = raw_env_pem.encode("utf-8")
        elif os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip():
            cred_path = Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"])
            if cred_path.is_file():
                cred_json = json.loads(cred_path.read_text(encoding="utf-8"))
                if isinstance(cred_json.get("private_key"), str):
                    pem_bytes = cred_json["private_key"].encode("utf-8")
                if not service_account_email and isinstance(cred_json.get("client_email"), str):
                    self.service_account_email = cred_json["client_email"]

        if not self.service_account_email:
            raise RuntimeError("GCS_SERVICE_ACCOUNT_EMAIL or a service-account credential file is required.")

        self.use_iam_signblob = (
            (
                os.environ.get("GCS_USE_IAM_SIGNBLOB", "").strip() == "1"
                or (on_cloud_run and pem_bytes is None)
            )
            if use_iam_signblob is None
            else use_iam_signblob
        )

        self._rsa_private_key: rsa.RSAPrivateKey | None = None
        self._rsa_public_key: rsa.RSAPublicKey | None = None
        if pem_bytes is not None:
            loaded = serialization.load_pem_private_key(pem_bytes, password=None)
            if not isinstance(loaded, rsa.RSAPrivateKey):
                raise ValueError("GCS V4 URL signing requires an RSA private key.")
            self._rsa_private_key = loaded
            self._rsa_public_key = loaded.public_key()
        elif not self.use_iam_signblob:
            if on_cloud_run:
                raise RuntimeError(
                    "Cloud Run GCS adapter requires GCS_USE_IAM_SIGNBLOB=1 or an RSA service account key."
                )
            ephemeral_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            self._rsa_private_key = ephemeral_key
            self._rsa_public_key = ephemeral_key.public_key()

        self._in_memory_mirror: dict[tuple[str, str], tuple[bytes, StoredObjectMetadata]] = {}

    def _client(self) -> httpx.Client:
        if self._http_client is None:
            self._http_client = httpx.Client(timeout=15.0)
        return self._http_client

    def _fetch_metadata_access_token(self) -> str:
        client = self._client()
        resp = client.get(
            "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
            headers={"Metadata-Flavor": "Google"},
        )
        if resp.status_code != 200:
            raise RuntimeError(
                f"GCP metadata server token fetch failed with HTTP {resp.status_code}."
            )
        token = resp.json().get("access_token")
        if not isinstance(token, str) or not token:
            raise RuntimeError("GCP metadata server returned empty access_token.")
        return token

    def _sign_bytes_rsa_sha256(self, payload: bytes) -> bytes:
        if self._rsa_private_key is not None:
            return self._rsa_private_key.sign(payload, padding.PKCS1v15(), hashes.SHA256())
        if self.use_iam_signblob:
            token = self._fetch_metadata_access_token()
            iam_url = (
                "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
                f"{urllib.parse.quote(self.service_account_email, safe='')}:signBlob"
            )
            resp = self._client().post(
                iam_url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"payload": base64.b64encode(payload).decode("ascii")},
            )
            if resp.status_code != 200:
                raise RuntimeError(f"Cloud IAM signBlob failed with HTTP {resp.status_code}.")
            signed_b64 = resp.json().get("signedBlob")
            if not isinstance(signed_b64, str) or not signed_b64:
                raise RuntimeError("Cloud IAM signBlob response missing signedBlob.")
            return base64.b64decode(signed_b64)
        raise RuntimeError("No RSA private key or IAM signBlob signer configured.")

    def _select_target(self, is_fti: bool) -> tuple[StorageDomain, str, str]:
        if is_fti:
            if not os.environ.get("FTI_DATABASE_URL", "").strip():
                raise StorageUnavailableError(
                    "FTI storage is disabled until a separate FTI database is configured."
                )
            if not self.fti_bucket or not self.fti_kms_key_name:
                raise StorageUnavailableError("FTI object storage is not configured.")
            return "fti", self.fti_bucket, self.fti_kms_key_name
        return "operational", self.operational_bucket, self.operational_kms_key_name

    def _build_v4_canonical_and_string_to_sign(
        self,
        *,
        method: Literal["PUT", "GET", "HEAD", "DELETE"],
        bucket: str,
        object_key: str,
        ttl_seconds: int,
        signed_headers: dict[str, str],
        goog_date: str,
    ) -> tuple[str, str, str]:
        date_stamp = goog_date[:8]
        host = "storage.googleapis.com"
        hdr_map = {"host": host, **{k.lower(): v.strip() for k, v in signed_headers.items()}}
        sorted_hdr_keys = sorted(hdr_map.keys())
        signed_headers_str = ";".join(sorted_hdr_keys)
        canonical_headers = "".join(f"{k}:{hdr_map[k]}\n" for k in sorted_hdr_keys)

        credential_scope = f"{date_stamp}/auto/storage/goog4_request"
        query_params = {
            "X-Goog-Algorithm": "GOOG4-RSA-SHA256",
            "X-Goog-Credential": f"{self.service_account_email}/{credential_scope}",
            "X-Goog-Date": goog_date,
            "X-Goog-Expires": str(ttl_seconds),
            "X-Goog-SignedHeaders": signed_headers_str,
        }
        canonical_qs = "&".join(
            f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(query_params[k], safe='')}"
            for k in sorted(query_params.keys())
        )
        canonical_uri = f"/{bucket}/{urllib.parse.quote(object_key.lstrip('/'), safe='/')}"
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
                "GOOG4-RSA-SHA256",
                goog_date,
                credential_scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        return f"https://{host}{canonical_uri}?{canonical_qs}", string_to_sign, signed_headers_str

    def _presign_gcs_v4_url(
        self,
        *,
        method: Literal["PUT", "GET", "HEAD", "DELETE"],
        bucket: str,
        object_key: str,
        ttl_seconds: int,
        signed_headers: dict[str, str],
        now_utc: datetime,
    ) -> str:
        goog_date = now_utc.strftime("%Y%m%dT%H%M%SZ")
        base_url, string_to_sign, _ = self._build_v4_canonical_and_string_to_sign(
            method=method,
            bucket=bucket,
            object_key=object_key,
            ttl_seconds=ttl_seconds,
            signed_headers=signed_headers,
            goog_date=goog_date,
        )
        sig_hex = self._sign_bytes_rsa_sha256(string_to_sign.encode("utf-8")).hex()
        return f"{base_url}&X-Goog-Signature={sig_hex}"

    def verify_v4_url_signature(
        self,
        *,
        url: str,
        method: Literal["PUT", "GET", "HEAD", "DELETE"],
        signed_headers: dict[str, str],
        public_key: rsa.RSAPublicKey | None = None,
    ) -> bool:
        pub = public_key or self._rsa_public_key
        if pub is None:
            raise ValueError("RSA public key required to verify GOOG4-RSA-SHA256 URL signature.")
        parsed = urllib.parse.urlsplit(url)
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("X-Goog-Algorithm") != ["GOOG4-RSA-SHA256"]:
            return False
        goog_date = qs.get("X-Goog-Date", [""])[0]
        ttl = int(qs.get("X-Goog-Expires", ["0"])[0])
        sig_hex = qs.get("X-Goog-Signature", [""])[0]
        path_parts = parsed.path.lstrip("/").split("/", 1)
        if len(path_parts) != 2 or not goog_date or not sig_hex:
            return False
        bucket, raw_key = path_parts[0], urllib.parse.unquote(path_parts[1])
        _, string_to_sign, _ = self._build_v4_canonical_and_string_to_sign(
            method=method,
            bucket=bucket,
            object_key=raw_key,
            ttl_seconds=ttl,
            signed_headers=signed_headers,
            goog_date=goog_date,
        )
        try:
            pub.verify(
                bytes.fromhex(sig_hex),
                string_to_sign.encode("utf-8"),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            return True
        except (InvalidSignature, ValueError):
            return False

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
        now = now_utc or datetime.now(UTC)
        clean_sha = _validate_sha256_hex(expected_sha256)
        domain, bucket, kms_key = self._select_target(is_fti)
        clean_agency = agency_id.strip().lower()
        clean_case = case_id.strip()
        clean_obj = object_id.strip()
        object_key = f"{domain}/{clean_agency}/{clean_case}/{clean_obj}"
        enc_ctx = _build_encryption_context(
            agency_id=clean_agency,
            case_id=clean_case,
            storage_domain=domain,
            irc_authority_code=irc_authority_code,
        )
        worm_until = now + timedelta(days=self._worm_days)
        enc_ctx_b64 = base64.urlsafe_b64encode(
            json.dumps(enc_ctx, sort_keys=True).encode("utf-8")
        ).decode("ascii")
        required_headers = {
            "Content-Type": expected_mime_type,
            "x-goog-encryption-kms-key-name": kms_key,
            "x-goog-content-sha256": clean_sha,
            "x-goog-meta-agency-id": clean_agency,
            "x-goog-meta-storage-domain": domain,
            "x-goog-meta-worm-retain-until": worm_until.isoformat(),
            "x-goog-meta-enc-ctx": enc_ctx_b64,
        }
        url = self._presign_gcs_v4_url(
            method="PUT",
            bucket=bucket,
            object_key=object_key,
            ttl_seconds=PUT_URL_TTL_SECONDS,
            signed_headers=required_headers,
            now_utc=now,
        )
        return PresignedUploadTicket(
            ticket_id=f"gcs_{clean_sha[:16]}",
            storage_domain=domain,
            bucket=bucket,
            object_key=object_key,
            upload_url=url,
            expires_at=now + timedelta(seconds=PUT_URL_TTL_SECONDS),
            expected_mime_type=expected_mime_type,
            expected_sha256=clean_sha,
            max_bytes=min(max_bytes, MAX_UPLOAD_BYTES_DEFAULT),
            kms_key_arn=kms_key,
            kms_encryption_context=enc_ctx,
            required_headers=required_headers,
            worm_retain_until=worm_until,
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
        url = self._presign_gcs_v4_url(
            method="GET",
            bucket=bucket,
            object_key=object_key,
            ttl_seconds=GET_URL_TTL_SECONDS,
            signed_headers={},
            now_utc=now,
        )
        return PresignedDownloadTicket(
            storage_domain=domain,
            bucket=bucket,
            object_key=object_key,
            download_url=url,
            expires_at=now + timedelta(seconds=GET_URL_TTL_SECONDS),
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
            provider_label="GCS",
        )

        existing = self.head_object(
            is_fti=(ticket.storage_domain == "fti"),
            object_key=ticket.object_key,
        )
        if existing is not None and now < existing.worm_retain_until:
            raise PermissionError(
                f"GCS Bucket Lock COMPLIANCE active on {ticket.object_key} until {existing.worm_retain_until.isoformat()}."
            )

        # GCS reports md5Hash for each object and an MD5-style ETag for simple uploads, so the
        # offline ETag copies that format. Integrity is checked with sha256_digest, never with this.
        etag = f'"{hashlib.md5(raw_bytes, usedforsecurity=False).hexdigest()}"'
        if self.live_http:
            send_headers = dict(provided_headers or ticket.required_headers)
            resp = self._client().put(ticket.upload_url, content=raw_bytes, headers=send_headers)
            if resp.status_code not in (200, 201):
                raise RuntimeError(
                    f"GCS PUT upload failed with HTTP {resp.status_code}: {resp.text[:200]}"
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
            self._in_memory_mirror[(ticket.storage_domain, ticket.object_key)] = (
                bytes(raw_bytes),
                meta,
            )
        return meta

    def get_via_ticket(
        self,
        ticket: PresignedDownloadTicket,
        now_utc: datetime | None = None,
    ) -> bytes:
        now = now_utc or datetime.now(UTC)
        if now > ticket.expires_at:
            raise PermissionError("GCS presigned GET ticket has expired.")
        if self.live_http:
            resp = self._client().get(ticket.download_url)
            if resp.status_code == 404:
                raise FileNotFoundError(f"Stored GCS object not found: {ticket.object_key}")
            if resp.status_code != 200:
                raise RuntimeError(f"GCS GET download failed with HTTP {resp.status_code}.")
            return resp.content
        key = (ticket.storage_domain, ticket.object_key)
        if key not in self._in_memory_mirror:
            raise FileNotFoundError(f"Stored GCS object not found: {ticket.object_key}")
        return self._in_memory_mirror[key][0]

    def head_object(self, *, is_fti: bool, object_key: str) -> StoredObjectMetadata | None:
        domain, bucket, kms_key = self._select_target(is_fti)
        if self.live_http:
            now = datetime.now(UTC)
            head_url = self._presign_gcs_v4_url(
                method="HEAD",
                bucket=bucket,
                object_key=object_key,
                ttl_seconds=GET_URL_TTL_SECONDS,
                signed_headers={},
                now_utc=now,
            )
            resp = self._client().head(head_url)
            if resp.status_code == 404:
                return None
            if resp.status_code != 200:
                raise RuntimeError(f"GCS HEAD request failed with HTTP {resp.status_code}.")
            hdrs = resp.headers
            worm_raw = hdrs.get("x-goog-meta-worm-retain-until")
            worm_dt = (
                datetime.fromisoformat(worm_raw)
                if worm_raw
                else now + timedelta(days=self._worm_days)
            )
            enc_ctx_raw = hdrs.get("x-goog-meta-enc-ctx", "")
            enc_ctx: dict[str, str] = {}
            if enc_ctx_raw:
                enc_ctx = cast(
                    dict[str, str],
                    json.loads(base64.urlsafe_b64decode(enc_ctx_raw.encode("ascii")).decode("utf-8")),
                )
            return StoredObjectMetadata(
                storage_domain=domain,
                bucket=bucket,
                object_key=object_key,
                byte_length=int(hdrs.get("content-length", "0")),
                mime_type=hdrs.get("content-type", "application/octet-stream"),
                sha256_digest=hdrs.get("x-goog-content-sha256", "0" * 64),
                etag=hdrs.get("etag", '""'),
                kms_key_arn=hdrs.get("x-goog-encryption-kms-key-name", kms_key),
                kms_encryption_context=enc_ctx,
                worm_mode="COMPLIANCE",
                worm_retain_until=worm_dt,
                stored_at=now,
            )
        entry = self._in_memory_mirror.get((domain, object_key))
        return entry[1] if entry is not None else None

    def delete_object(
        self,
        *,
        is_fti: bool,
        object_key: str,
        now_utc: datetime | None = None,
    ) -> None:
        now = now_utc or datetime.now(UTC)
        domain, bucket, _ = self._select_target(is_fti)
        meta = self.head_object(is_fti=is_fti, object_key=object_key)
        if meta is None:
            return
        if now < meta.worm_retain_until:
            raise PermissionError(
                f"GCS Bucket Lock COMPLIANCE prohibits deleting {object_key} before {meta.worm_retain_until.isoformat()}."
            )
        if self.live_http:
            del_url = self._presign_gcs_v4_url(
                method="DELETE",
                bucket=bucket,
                object_key=object_key,
                ttl_seconds=GET_URL_TTL_SECONDS,
                signed_headers={},
                now_utc=now,
            )
            resp = self._client().delete(del_url)
            if resp.status_code not in (200, 204, 404):
                raise RuntimeError(f"GCS DELETE request failed with HTTP {resp.status_code}.")
            return
        self._in_memory_mirror.pop((domain, object_key), None)


