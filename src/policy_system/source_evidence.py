from __future__ import annotations

import codecs
import http.client
import ipaddress
import re
import socket
import ssl
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from email.message import Message
from html.parser import HTMLParser
from importlib.resources import files
from io import BytesIO
from typing import Protocol
from urllib.parse import urlsplit

from pypdf import PdfReader

MAX_SOURCE_URL_LENGTH = 2048
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_EXTRACTED_TEXT_CHARS = 1_000_000
MAX_PDF_PAGES = 100
SOURCE_TIMEOUT_SECONDS = 8.0


class SourceEvidenceError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.public_message = message
        super().__init__(f"{code}: {message}")


def _valid_dns_hostname(host: str) -> bool:
    if not host or len(host) > 253 or "." not in host or host.endswith("."):
        return False
    for label in host.split("."):
        if (
            not label
            or len(label) > 63
            or label[0] == "-"
            or label[-1] == "-"
            or not all(
                character.isascii() and (character.isalnum() or character == "-")
                for character in label
            )
        ):
            return False
    return True


def _load_approved_source_hosts() -> frozenset[str]:
    source_file = files("policy_system").joinpath("data", "approved_source_hosts.txt")
    hosts = frozenset(
        line.strip()
        for line in source_file.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    if not hosts or any(host != host.lower() or not _valid_dns_hostname(host) for host in hosts):
        raise RuntimeError("The reviewed source-host manifest contains invalid entries.")
    return hosts


APPROVED_SOURCE_HOSTS = _load_approved_source_hosts()


@dataclass(frozen=True)
class SourceHttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


class SourceHttpTransport(Protocol):
    def get(
        self,
        host: str,
        address: str,
        request_target: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
    ) -> SourceHttpResponse: ...


class SourceTextRetriever(Protocol):
    def retrieve_text(self, url: str) -> str: ...


AddressResolver = Callable[[str], Sequence[str]]


def resolve_public_addresses(host: str) -> Sequence[str]:
    try:
        results = socket.getaddrinfo(
            host,
            443,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
            proto=socket.IPPROTO_TCP,
        )
    except socket.gaierror as exc:
        raise SourceEvidenceError(
            "SOURCE_DNS_FAILED",
            "The approved source hostname could not be resolved.",
        ) from exc
    addresses = tuple(dict.fromkeys(str(result[4][0]) for result in results))
    if not addresses:
        raise SourceEvidenceError(
            "SOURCE_DNS_FAILED",
            "The approved source hostname returned no network addresses.",
        )
    return addresses


def _is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if getattr(address, "ipv4_mapped", None) is not None:
        return False
    return (
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_reserved
        and not address.is_unspecified
    )


def _validated_request_target(
    url: str,
    allowed_hosts: frozenset[str],
) -> tuple[str, str]:
    if (
        not url
        or len(url) > MAX_SOURCE_URL_LENGTH
        or url != url.strip()
        or any(ord(character) < 0x20 or ord(character) == 0x7F for character in url)
    ):
        raise SourceEvidenceError(
            "SOURCE_URL_UNSAFE",
            "The source URL is malformed or exceeds the supported length.",
        )
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise SourceEvidenceError(
            "SOURCE_URL_UNSAFE",
            "The source URL has an invalid hostname or port.",
        ) from exc

    raw_host = parts.hostname
    if (
        parts.scheme.lower() != "https"
        or raw_host is None
        or parts.username is not None
        or parts.password is not None
        or "#" in url
        or parts.fragment
        or (port is not None and port != 443)
    ):
        raise SourceEvidenceError(
            "SOURCE_URL_UNSAFE",
            "Use an approved HTTPS URL without credentials, fragments, or nonstandard ports.",
        )

    try:
        host = raw_host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise SourceEvidenceError(
            "SOURCE_URL_UNSAFE",
            "The source hostname is not valid internationalized DNS.",
        ) from exc
    if host.endswith(".") or not _valid_dns_hostname(host):
        raise SourceEvidenceError(
            "SOURCE_URL_UNSAFE",
            "The source URL must use a fully qualified DNS hostname.",
        )
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise SourceEvidenceError(
            "SOURCE_URL_UNSAFE",
            "IP-address source URLs are not approved.",
        )
    if host not in allowed_hosts:
        raise SourceEvidenceError(
            "SOURCE_HOST_NOT_APPROVED",
            "The source hostname is not on the reviewed allowlist.",
        )

    path = parts.path or "/"
    if not path.startswith("/"):
        raise SourceEvidenceError(
            "SOURCE_URL_UNSAFE",
            "The source URL path is malformed.",
        )
    return host, path + (f"?{parts.query}" if parts.query else "")


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: str, timeout_seconds: float) -> None:
        self._source_ssl_context = ssl.create_default_context()
        super().__init__(
            host=host,
            port=443,
            timeout=timeout_seconds,
            context=self._source_ssl_context,
        )
        self._resolved_address = address

    def connect(self) -> None:
        raw_socket = socket.create_connection(
            (self._resolved_address, self.port),
            self.timeout,
        )
        try:
            self.sock = self._source_ssl_context.wrap_socket(
                raw_socket,
                server_hostname=self.host,
            )
        except Exception:
            raw_socket.close()
            raise


class PinnedHttpsTransport:
    def get(
        self,
        host: str,
        address: str,
        request_target: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
    ) -> SourceHttpResponse:
        connection = _PinnedHTTPSConnection(host, address, timeout_seconds)
        try:
            connection.request(
                "GET",
                request_target,
                headers={
                    "Accept": "text/html, application/pdf",
                    "Accept-Encoding": "identity",
                    "Host": host,
                    "User-Agent": "policy-system-source-evidence/1.0",
                },
            )
            response = connection.getresponse()
            headers: dict[str, str] = {}
            for name, value in response.getheaders():
                key = name.lower()
                headers[key] = f"{headers[key]}, {value}" if key in headers else value
            if response.status != 200:
                return SourceHttpResponse(response.status, headers, b"")

            body = bytearray()
            deadline = time.monotonic() + timeout_seconds
            while len(body) <= max_bytes:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SourceEvidenceError(
                        "SOURCE_TIMEOUT",
                        "The source response exceeded the time limit.",
                    )
                if connection.sock is not None:
                    connection.sock.settimeout(remaining)
                chunk = response.read1(min(64 * 1024, max_bytes + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            return SourceHttpResponse(response.status, headers, bytes(body))
        except SourceEvidenceError:
            raise
        except TimeoutError as exc:
            raise SourceEvidenceError(
                "SOURCE_TIMEOUT",
                "The source server did not respond within the time limit.",
            ) from exc
        except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
            raise SourceEvidenceError(
                "SOURCE_FETCH_FAILED",
                "The approved source page could not be retrieved.",
            ) from exc
        finally:
            connection.close()


class _ReadableHtmlText(HTMLParser):
    _IGNORED_TAGS = {"script", "style", "noscript", "template", "svg", "canvas"}
    _BLOCK_TAGS = {
        "address",
        "article",
        "aside",
        "blockquote",
        "br",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "section",
        "table",
        "td",
        "th",
        "tr",
        "ul",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._ignored: list[str] = []
        self._character_count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in self._IGNORED_TAGS:
            self._ignored.append(tag)
            return
        if not self._ignored and tag in self._BLOCK_TAGS:
            self.parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if tag in self._ignored:
                reverse_index = self._ignored[::-1].index(tag)
                index = len(self._ignored) - reverse_index - 1
                del self._ignored[index:]
            return
        if tag in self._BLOCK_TAGS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._ignored:
            return
        self._character_count += len(data)
        if self._character_count > MAX_EXTRACTED_TEXT_CHARS:
            raise SourceEvidenceError(
                "SOURCE_EXTRACTION_FAILED",
                "The extracted source text exceeded the supported limit.",
            )
        self.parts.append(data)


def normalize_source_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def source_contains_exact_excerpt(source_text: str, excerpt: str) -> bool:
    normalized_excerpt = normalize_source_text(excerpt)
    return bool(normalized_excerpt) and normalized_excerpt in normalize_source_text(source_text)


class ApprovedSourceRetriever:
    def __init__(
        self,
        *,
        allowed_hosts: frozenset[str] = APPROVED_SOURCE_HOSTS,
        resolver: AddressResolver = resolve_public_addresses,
        transport: SourceHttpTransport | None = None,
        max_response_bytes: int = MAX_RESPONSE_BYTES,
        timeout_seconds: float = SOURCE_TIMEOUT_SECONDS,
    ) -> None:
        self._allowed_hosts = allowed_hosts
        self._resolver = resolver
        self._transport = transport or PinnedHttpsTransport()
        self._max_response_bytes = max_response_bytes
        self._timeout_seconds = timeout_seconds

    def retrieve_text(self, url: str) -> str:
        host, request_target = _validated_request_target(url, self._allowed_hosts)
        try:
            addresses = tuple(dict.fromkeys(self._resolver(host)))
        except SourceEvidenceError:
            raise
        except TimeoutError as exc:
            raise SourceEvidenceError(
                "SOURCE_TIMEOUT",
                "The approved source hostname did not resolve within the time limit.",
            ) from exc
        except OSError as exc:
            raise SourceEvidenceError(
                "SOURCE_DNS_FAILED",
                "The approved source hostname could not be resolved.",
            ) from exc
        except Exception as exc:
            raise SourceEvidenceError(
                "SOURCE_DNS_FAILED",
                "The approved source hostname could not be resolved.",
            ) from exc

        if not addresses:
            raise SourceEvidenceError(
                "SOURCE_DNS_FAILED",
                "The approved source hostname returned no network addresses.",
            )
        if any(not _is_public_address(address) for address in addresses):
            raise SourceEvidenceError(
                "SOURCE_DESTINATION_UNSAFE",
                "The source hostname resolved to a non-public network address.",
            )

        try:
            response = self._transport.get(
                host,
                addresses[0],
                request_target,
                max_bytes=self._max_response_bytes,
                timeout_seconds=self._timeout_seconds,
            )
        except SourceEvidenceError:
            raise
        except TimeoutError as exc:
            raise SourceEvidenceError(
                "SOURCE_TIMEOUT",
                "The source server did not respond within the time limit.",
            ) from exc
        except Exception as exc:
            raise SourceEvidenceError(
                "SOURCE_FETCH_FAILED",
                "The approved source page could not be retrieved.",
            ) from exc

        if response.status in {301, 302, 303, 307, 308}:
            raise SourceEvidenceError(
                "SOURCE_REDIRECT_REJECTED",
                "Source redirects are not followed.",
            )
        if response.status != 200:
            raise SourceEvidenceError(
                "SOURCE_FETCH_FAILED",
                "The source server did not return a successful page.",
            )

        headers = {name.lower(): value for name, value in response.headers.items()}
        content_length = headers.get("content-length")
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except ValueError as exc:
                raise SourceEvidenceError(
                    "SOURCE_RESPONSE_INVALID",
                    "The source response has an invalid size header.",
                ) from exc
            if declared_size < 0:
                raise SourceEvidenceError(
                    "SOURCE_RESPONSE_INVALID",
                    "The source response has an invalid size header.",
                )
            if declared_size > self._max_response_bytes:
                raise SourceEvidenceError(
                    "SOURCE_RESPONSE_TOO_LARGE",
                    "The source response exceeds the supported size limit.",
                )
        if len(response.body) > self._max_response_bytes:
            raise SourceEvidenceError(
                "SOURCE_RESPONSE_TOO_LARGE",
                "The source response exceeds the supported size limit.",
            )
        content_encoding = headers.get("content-encoding", "identity").strip().lower()
        if content_encoding not in {"", "identity"}:
            raise SourceEvidenceError(
                "SOURCE_CONTENT_TYPE_UNSUPPORTED",
                "Compressed source responses are not supported.",
            )

        content_type_value = headers.get("content-type")
        if not content_type_value:
            raise SourceEvidenceError(
                "SOURCE_CONTENT_TYPE_UNSUPPORTED",
                "The source response did not identify supported HTML or PDF content.",
            )
        content_type = Message()
        content_type["content-type"] = content_type_value
        media_type = content_type.get_content_type().lower()
        if media_type == "text/html":
            return self._extract_html(response.body, content_type.get_content_charset())
        if media_type == "application/pdf":
            return self._extract_pdf(response.body)
        raise SourceEvidenceError(
            "SOURCE_CONTENT_TYPE_UNSUPPORTED",
            "Only HTML pages and PDF documents are supported.",
        )

    @staticmethod
    def _extract_html(body: bytes, charset: str | None) -> str:
        encoding = charset or "utf-8"
        try:
            codecs.lookup(encoding)
            html = body.decode(encoding, errors="strict")
            parser = _ReadableHtmlText()
            parser.feed(html)
            parser.close()
        except SourceEvidenceError:
            raise
        except Exception as exc:
            raise SourceEvidenceError(
                "SOURCE_EXTRACTION_FAILED",
                "The HTML source text could not be extracted.",
            ) from exc
        text = normalize_source_text("".join(parser.parts))
        if not text:
            raise SourceEvidenceError(
                "SOURCE_EXTRACTION_FAILED",
                "The HTML page contained no readable text.",
            )
        return text

    @staticmethod
    def _extract_pdf(body: bytes) -> str:
        try:
            reader = PdfReader(BytesIO(body), strict=True)
            if reader.is_encrypted:
                raise SourceEvidenceError(
                    "SOURCE_EXTRACTION_FAILED",
                    "Encrypted PDF sources are not supported.",
                )
            if not reader.pages or len(reader.pages) > MAX_PDF_PAGES:
                raise SourceEvidenceError(
                    "SOURCE_EXTRACTION_FAILED",
                    "The PDF page count is outside the supported range.",
                )
            pages: list[str] = []
            character_count = 0
            for page in reader.pages:
                page_text = page.extract_text() or ""
                character_count += len(page_text)
                if character_count > MAX_EXTRACTED_TEXT_CHARS:
                    raise SourceEvidenceError(
                        "SOURCE_EXTRACTION_FAILED",
                        "The extracted source text exceeded the supported limit.",
                    )
                pages.append(page_text)
        except SourceEvidenceError:
            raise
        except Exception as exc:
            raise SourceEvidenceError(
                "SOURCE_EXTRACTION_FAILED",
                "The PDF source text could not be extracted.",
            ) from exc
        text = normalize_source_text("\n".join(pages))
        if not text:
            raise SourceEvidenceError(
                "SOURCE_EXTRACTION_FAILED",
                "The PDF contained no readable text.",
            )
        return text
