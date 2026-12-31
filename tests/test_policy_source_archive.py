"""Complete source archives are read as data, with no path extraction or code execution."""

from __future__ import annotations

import gzip
import io
import tarfile
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pytest

from policy_system.read_and_change_rules.policy_sources.github_source_repository import (
    GitHubRepositoryReader,
    RepositoryAccessError,
    decode_source_archive,
)


def source_archive(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, value in files:
            member = tarfile.TarInfo(name)
            if value is None:
                member.type = tarfile.SYMTYPE
                member.linkname = "/etc/passwd"
                archive.addfile(member)
            else:
                raw = value.encode()
                member.size = len(raw)
                archive.addfile(member, io.BytesIO(raw))
    return gzip.compress(buffer.getvalue())


def test_archive_includes_moved_json_sql_and_axioms_not_only_original_folder():
    encoded = source_archive([
        ("root/moved/rules.json", '{"rules": []}'),
        ("root/database/seed.sql", "SELECT 'full policy evidence';"),
        ("root/axioms/renamed.ts", "export const conditions = []"),
        ("root/formal/rules.smt2", "(assert true)"),
        ("root/image.png", "not a text-source format"),
    ])
    assert decode_source_archive(encoded) == {
        "moved/rules.json": '{"rules": []}',
        "database/seed.sql": "SELECT 'full policy evidence';",
        "axioms/renamed.ts": "export const conditions = []",
        "formal/rules.smt2": "(assert true)",
    }


@pytest.mark.parametrize("files", [
    [("root/../escape.sql", "SELECT 1")],
    [("root/linked.sql", None)],
    [("root/same.json", "{}"), ("root/same.json", "[]")],
])
def test_unsafe_or_ambiguous_archive_paths_fail_explicitly(files):
    with pytest.raises(RepositoryAccessError):
        decode_source_archive(source_archive(files))


def test_truncated_archive_never_yields_partial_source_files():
    encoded = source_archive([("root/rules.json", '{"rules": []}')])
    for partial in (encoded[:10], encoded[:-8], b"not gzip"):
        with pytest.raises(RepositoryAccessError):
            decode_source_archive(partial)


def test_source_file_limit_is_explicit_not_a_partial_read():
    with pytest.raises(RepositoryAccessError, match="file-size"):
        decode_source_archive(source_archive([("root/large.sql", "x" * 8_000_001)]))


@pytest.mark.parametrize("limit_name,limit", [
    ("MAX_ARCHIVE_DOWNLOAD_BYTES", 10),
    ("MAX_ARCHIVE_EXPANDED_BYTES", 100),
    ("MAX_SOURCE_CORPUS_BYTES", 1),
])
def test_archive_limits_fail_instead_of_returning_partial_results(limit_name, limit):
    encoded = source_archive([("root/a.sql", "SELECT 1;"), ("root/b.sql", "SELECT 2;")])
    with patch("policy_system.read_and_change_rules.policy_sources.github_source_repository." + limit_name, limit), pytest.raises(
        RepositoryAccessError, match="exceed",
    ):
        decode_source_archive(encoded)


def test_streaming_skips_unrelated_large_assets_without_changing_source_text():
    encoded = source_archive([
        ("root/large.video", "x" * 200_000),
        ("root/rules.sql", "SELECT 'complete quotation';"),
    ])
    with patch("policy_system.read_and_change_rules.policy_sources.github_source_repository.MAX_SOURCE_FILE_BYTES", 100):
        assert decode_source_archive(io.BytesIO(encoded)) == {
            "rules.sql": "SELECT 'complete quotation';",
        }


def test_archive_uses_full_commit_and_does_not_forward_api_credential():
    reader = GitHubRepositoryReader()
    opener = MagicMock()
    encoded = source_archive([("root/rules.json", "{}")])
    opener.open.side_effect = [
        HTTPError("https://api.github.com", 302, "Found", {
            "Location": "https://codeload.github.com/owner/repo/legacy.tar.gz/" + "b" * 40,
        }, None),
        io.BytesIO(encoded),
    ]
    with patch.dict("os.environ", {"POLICY_SOURCE_GITHUB_TOKEN": "fixture-only"}), patch(
        "policy_system.read_and_change_rules.policy_sources.github_source_repository.build_opener", return_value=opener,
    ):
        assert reader.read_sources("owner/repo", "b" * 40) == {"rules.json": "{}"}
    initial = opener.open.call_args_list[0].args[0]
    archive = opener.open.call_args_list[1].args[0]
    assert initial.full_url.endswith("/tarball/" + "b" * 40)
    assert initial.get_header("Authorization") == "Bearer fixture-only"
    assert archive.get_header("Authorization") is None


@pytest.mark.parametrize("location", [
    "https://evil.test/archive", "http://codeload.github.com/archive",
    "https://codeload.github.com:444/archive", "https://user@codeload.github.com/archive",
])
def test_archive_redirects_are_limited_to_github_archive_host(location):
    opener = MagicMock()
    opener.open.side_effect = HTTPError(
        "https://api.github.com", 302, "Found", {"Location": location}, None,
    )
    with patch.dict("os.environ", {"POLICY_SOURCE_GITHUB_TOKEN": "fixture-only"}), patch(
        "policy_system.read_and_change_rules.policy_sources.github_source_repository.build_opener", return_value=opener,
    ), pytest.raises(RepositoryAccessError, match="redirect"):
        GitHubRepositoryReader().read_sources("owner/repo", "b" * 40)
    assert opener.open.call_count == 1
