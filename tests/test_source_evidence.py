from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from policy_system.read_and_change_rules.policy_sources.source_evidence import (
    ApprovedSourceRetriever,
    PinnedHttpsTransport,
    SourceEvidenceError,
    SourceHttpResponse,
    _PinnedHTTPSConnection,
    load_approved_source_hosts,
    source_contains_exact_excerpt,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

ROOT = Path(__file__).resolve().parents[1]
HOST = "evidence.test"
URL = f"https://{HOST}/source"
PUBLIC_ADDRESS = "8.8.8.8"


class FakeTransport:
    def __init__(
        self,
        response: SourceHttpResponse | None = None,
        error: Exception | None = None,
    ) -> None:
        self.response = response
        self.error = error
        self.calls: list[tuple[str, str, str]] = []

    def get(
        self,
        host: str,
        address: str,
        request_target: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
    ) -> SourceHttpResponse:
        del max_bytes, timeout_seconds
        self.calls.append((host, address, request_target))
        if self.error is not None:
            raise self.error
        assert self.response is not None
        return self.response


def retriever(
    transport: FakeTransport,
    *,
    addresses: tuple[str, ...] = (PUBLIC_ADDRESS,),
    max_response_bytes: int = 1024,
) -> ApprovedSourceRetriever:
    return ApprovedSourceRetriever(
        allowed_hosts=frozenset({HOST}),
        resolver=lambda _: addresses,
        transport=transport,
        max_response_bytes=max_response_bytes,
    )


def make_pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(stream)).encode("ascii")
        + b" >>\nstream\n"
        + stream
        + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, item in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode("ascii"))
        output.extend(item)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010} 00000 n \n".encode("ascii"))
    output.extend(
        b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n"
        + str(xref_offset).encode("ascii")
        + b"\n%%EOF\n"
    )
    return bytes(output)


class SourceEvidenceTests(unittest.TestCase):
    def test_manifest_includes_all_existing_policy_source_hosts(self) -> None:
        migrations = ROOT / "migrations"
        source_paths = [
            migrations / "002_seed_programs.sql",
            *sorted((ROOT / "src/policy_system/data").glob("*.json")),
        ]
        approved_hosts = load_approved_source_hosts(SeedSqlMemoryRepository())
        app_hosts: set[str] = set()
        for path in source_paths:
            for url in re.findall(r"https?://[^\s\"'<>`]+", path.read_text(encoding="utf-8")):
                host = urlsplit(url.rstrip(".,;)]}")).hostname
                if host:
                    app_hosts.add(host.lower())
        self.assertTrue(app_hosts)
        self.assertLessEqual(app_hosts, approved_hosts)
        self.assertEqual(len(approved_hosts), len(set(approved_hosts)))
        self.assertTrue(all(host == host.lower() for host in approved_hosts))
        self.assertFalse(any("*" in host for host in approved_hosts))

    def test_html_is_extracted_and_whitespace_only_is_normalized(self) -> None:
        html = (
            b"<html><head><script>not evidence</script></head><body>"
            b"<p>Households must meet a <strong>150% income limit.</strong></p>"
            b"</body></html>"
        )
        transport = FakeTransport(
            SourceHttpResponse(200, {"Content-Type": "text/html; charset=utf-8"}, html)
        )
        text = retriever(transport).retrieve_text(URL)
        self.assertTrue(
            source_contains_exact_excerpt(
                text,
                "Households must meet a\n 150% income limit.",
            )
        )
        self.assertFalse(source_contains_exact_excerpt(text, "households must meet"))
        self.assertFalse(source_contains_exact_excerpt(text, "150 percent income limit."))
        self.assertEqual(transport.calls, [(HOST, PUBLIC_ADDRESS, "/source")])

    def test_pdf_text_is_extracted_without_a_live_request(self) -> None:
        pdf = make_pdf("Official text states 150% of the federal poverty level.")
        transport = FakeTransport(
            SourceHttpResponse(200, {"Content-Type": "application/pdf"}, pdf)
        )
        text = retriever(transport).retrieve_text(URL)
        self.assertTrue(
            source_contains_exact_excerpt(
                text,
                "Official text states 150% of the federal poverty level.",
            )
        )
        self.assertEqual(transport.calls, [(HOST, PUBLIC_ADDRESS, "/source")])

    def test_inline_html_does_not_add_whitespace_inside_words(self) -> None:
        transport = FakeTransport(
            SourceHttpResponse(
                200, {"Content-Type": "text/html"}, b"<p>In<strong>come</strong> limit</p>"
            )
        )
        text = retriever(transport).retrieve_text(URL)
        self.assertEqual(text, "Income limit")
        self.assertFalse(source_contains_exact_excerpt(text, "In come"))

    def test_http_connection_close_response_can_still_be_read(self) -> None:
        connection = Mock()
        connection.sock = None
        response = Mock()
        response.status = 200
        response.getheaders.return_value = [("Content-Type", "text/html")]
        response.read1.side_effect = [b"<p>Source text</p>", b""]
        connection.getresponse.return_value = response
        with patch(
            "policy_system.read_and_change_rules.policy_sources.source_evidence._PinnedHTTPSConnection",
            return_value=connection,
        ):
            result = PinnedHttpsTransport().get(
                HOST, PUBLIC_ADDRESS, "/source", max_bytes=1024, timeout_seconds=2
            )
        self.assertEqual(result.body, b"<p>Source text</p>")
        connection.close.assert_called_once()

    def test_unapproved_and_unsafe_urls_are_rejected_before_dns_or_fetch(self) -> None:
        transport = FakeTransport(
            SourceHttpResponse(200, {"Content-Type": "text/html"}, b"source text")
        )
        instance = ApprovedSourceRetriever(
            allowed_hosts=frozenset({HOST}),
            resolver=lambda _: self.fail("unsafe URLs must not trigger DNS"),
            transport=transport,
        )
        cases = (
            ("http://evidence.test/source", "SOURCE_URL_UNSAFE"),
            ("https://user:pass@evidence.test/source", "SOURCE_URL_UNSAFE"),
            ("https://evidence.test:444/source", "SOURCE_URL_UNSAFE"),
            ("https://evidence.test/source#section", "SOURCE_URL_UNSAFE"),
            ("https://evidence.test/source#", "SOURCE_URL_UNSAFE"),
            ("https://evidence.test./source", "SOURCE_URL_UNSAFE"),
            ("https://127.0.0.1/source", "SOURCE_URL_UNSAFE"),
            ("https://other.test/source", "SOURCE_HOST_NOT_APPROVED"),
        )
        for url, code in cases:
            with self.subTest(url=url), self.assertRaises(SourceEvidenceError) as raised:
                instance.retrieve_text(url)
            self.assertEqual(raised.exception.code, code)
        self.assertEqual(transport.calls, [])

    def test_all_dns_answers_must_be_public(self) -> None:
        for unsafe_address in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "::1"):
            with self.subTest(address=unsafe_address):
                transport = FakeTransport(
                    SourceHttpResponse(200, {"Content-Type": "text/html"}, b"source")
                )
                instance = retriever(
                    transport,
                    addresses=(PUBLIC_ADDRESS, unsafe_address),
                )
                with self.assertRaises(SourceEvidenceError) as raised:
                    instance.retrieve_text(URL)
                self.assertEqual(raised.exception.code, "SOURCE_DESTINATION_UNSAFE")
                self.assertEqual(transport.calls, [])

    def test_transport_connects_to_pinned_address_with_hostname_tls_identity(self) -> None:
        connection_socket = Mock()
        tls_socket = Mock()
        ssl_context = Mock()
        ssl_context.wrap_socket.return_value = tls_socket
        with (
            patch(
                "policy_system.read_and_change_rules.policy_sources.source_evidence.ssl.create_default_context",
                return_value=ssl_context,
            ),
            patch(
                "policy_system.read_and_change_rules.policy_sources.source_evidence.socket.create_connection",
                return_value=connection_socket,
            ) as connect,
        ):
            connection = _PinnedHTTPSConnection(HOST, PUBLIC_ADDRESS, 3.0)
            connection.connect()
        connect.assert_called_once_with((PUBLIC_ADDRESS, 443), 3.0)
        ssl_context.wrap_socket.assert_called_once_with(
            connection_socket,
            server_hostname=HOST,
        )
        self.assertIs(connection.sock, tls_socket)
        connection.close()

    def test_redirects_are_rejected_without_following_location(self) -> None:
        transport = FakeTransport(
            SourceHttpResponse(
                302,
                {"Location": "https://other.test/source", "Content-Type": "text/html"},
                b"",
            )
        )
        with self.assertRaises(SourceEvidenceError) as raised:
            retriever(transport).retrieve_text(URL)
        self.assertEqual(raised.exception.code, "SOURCE_REDIRECT_REJECTED")
        self.assertEqual(len(transport.calls), 1)

    def test_unsupported_oversized_and_unreadable_responses_fail_closed(self) -> None:
        cases = (
            (
                SourceHttpResponse(200, {"Content-Type": "image/png"}, b"image"),
                1024,
                "SOURCE_CONTENT_TYPE_UNSUPPORTED",
            ),
            (
                SourceHttpResponse(
                    200,
                    {"Content-Type": "text/html", "Content-Length": "1025"},
                    b"",
                ),
                1024,
                "SOURCE_RESPONSE_TOO_LARGE",
            ),
            (
                SourceHttpResponse(
                    200,
                    {"Content-Type": "text/html", "Content-Encoding": "gzip"},
                    b"compressed",
                ),
                1024,
                "SOURCE_CONTENT_TYPE_UNSUPPORTED",
            ),
            (
                SourceHttpResponse(
                    200,
                    {"Content-Type": "text/html; charset=not-a-real-codec"},
                    b"body",
                ),
                1024,
                "SOURCE_EXTRACTION_FAILED",
            ),
            (
                SourceHttpResponse(200, {"Content-Type": "application/pdf"}, b"not a PDF"),
                1024,
                "SOURCE_EXTRACTION_FAILED",
            ),
            (
                SourceHttpResponse(200, {"Content-Type": "text/html"}, b"x" * 1025),
                1024,
                "SOURCE_RESPONSE_TOO_LARGE",
            ),
        )
        for response, limit, expected_code in cases:
            with self.subTest(
                code=expected_code,
                content_type=response.headers.get("Content-Type"),
            ):
                with self.assertRaises(SourceEvidenceError) as raised:
                    retriever(
                        FakeTransport(response),
                        max_response_bytes=limit,
                    ).retrieve_text(URL)
                self.assertEqual(raised.exception.code, expected_code)

    def test_network_timeout_is_unverified(self) -> None:
        instance = retriever(FakeTransport(error=TimeoutError("offline")))
        with self.assertRaises(SourceEvidenceError) as raised:
            instance.retrieve_text(URL)
        self.assertEqual(raised.exception.code, "SOURCE_TIMEOUT")

    def test_dns_failure_and_unsuccessful_status_are_unverified(self) -> None:
        for addresses in ((), ("not-an-address",), ("::ffff:8.8.8.8",)):
            with self.subTest(addresses=addresses):
                with self.assertRaises(SourceEvidenceError):
                    retriever(FakeTransport(), addresses=addresses).retrieve_text(URL)
        with self.assertRaises(SourceEvidenceError) as raised:
            retriever(
                FakeTransport(SourceHttpResponse(503, {"Content-Type": "text/html"}, b""))
            ).retrieve_text(URL)
        self.assertEqual(raised.exception.code, "SOURCE_FETCH_FAILED")

    def test_missing_exact_excerpt_is_not_a_match(self) -> None:
        self.assertFalse(
            source_contains_exact_excerpt(
                "Gross income must be no more than 150 percent.",
                "gross income must be no more than 150 percent.",
            )
        )
        self.assertFalse(source_contains_exact_excerpt("A source page.", ""))


if __name__ == "__main__":
    unittest.main()
