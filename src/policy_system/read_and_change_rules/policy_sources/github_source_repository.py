"""Read-only, revision-pinned access to upstream policy rule repositories."""

from __future__ import annotations

import base64
import binascii
import gzip
import io
import json
import os
import re
import tarfile
import zlib
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

MAX_ARCHIVE_DOWNLOAD_BYTES = 512_000_000
MAX_ARCHIVE_EXPANDED_BYTES = 512_000_000
MAX_SOURCE_CORPUS_BYTES = 128_000_000
MAX_SOURCE_FILE_BYTES = 8_000_000


class RepositoryAccessError(Exception):
    """A safe, non-secret repository failure suitable for the comparison report."""


class RepositoryReader(Protocol):
    def resolve_revision(self, repository: str) -> str: ...

    def revision_relationship(self, repository: str, pinned: str, target: str) -> str: ...

    def read_rules(self, repository: str, revision: str, path: str) -> list[dict[str, Any]]: ...

    def read_sources(self, repository: str, revision: str) -> dict[str, str]: ...


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


class GitHubRepositoryReader:
    """Only GETs validated repository metadata, commits and complete JSON files."""

    def _get(self, path: str) -> Any:
        token = os.environ.get("POLICY_SOURCE_GITHUB_TOKEN", "").strip()
        if not token:
            raise RepositoryAccessError("Repository read access is not configured.")
        request = Request(
            "https://api.github.com" + path,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "policy-source-comparison",
            },
            method="GET",
        )
        try:
            with build_opener(_NoRedirect()).open(request, timeout=15) as response:
                raw = response.read(8_000_001)
                if len(raw) > 8_000_000:
                    raise RepositoryAccessError(
                        "Repository response exceeded the comparison limit."
                    )
                return json.loads(raw)
        except HTTPError as exc:
            messages = {
                401: "Repository authentication was rejected.",
                403: "Repository access was denied or the API rate limit was reached.",
                404: "Repository, revision, or referenced file is unavailable to this credential.",
                429: "Repository API rate limit was reached.",
            }
            raise RepositoryAccessError(
                messages.get(exc.code, "Repository request did not complete.")
            ) from None
        except (URLError, TimeoutError, OSError, ValueError, RecursionError) as exc:
            raise RepositoryAccessError(
                "Repository response could not be retrieved or read."
            ) from exc

    @staticmethod
    def _repository(repository: str) -> str:
        if (
            not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            or any(part in {".", ".."} for part in repository.split("/"))
        ):
            raise RepositoryAccessError("The imported repository reference is invalid.")
        return repository

    def resolve_revision(self, repository: str) -> str:
        repository = self._repository(repository)
        metadata = self._get(f"/repos/{repository}")
        branch = metadata.get("default_branch") if isinstance(metadata, dict) else None
        if not isinstance(branch, str) or not branch:
            raise RepositoryAccessError("Repository default branch was not reported.")
        commit = self._get(f"/repos/{repository}/commits/{quote(branch, safe='')}")
        revision = commit.get("sha") if isinstance(commit, dict) else None
        if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise RepositoryAccessError("Repository revision could not be pinned.")
        return revision

    def revision_relationship(self, repository: str, pinned: str, target: str) -> str:
        repository = self._repository(repository)
        if not all(re.fullmatch(r"[0-9a-f]{40}", ref) for ref in (pinned, target)):
            raise RepositoryAccessError("Repository comparison revisions are invalid.")
        if pinned == target:
            return "identical"
        comparison = self._get(f"/repos/{repository}/compare/{pinned}...{target}")
        status = comparison.get("status") if isinstance(comparison, dict) else None
        if status not in {"ahead", "behind", "diverged", "identical"}:
            raise RepositoryAccessError("Repository revision ancestry could not be established.")
        return str(status)

    def read_rules(self, repository: str, revision: str, path: str) -> list[dict[str, Any]]:
        repository = self._repository(repository)
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise RepositoryAccessError("The imported revision must be a full commit hash.")
        if (
            not path.endswith(".json")
            or path.startswith("/")
            or any(part in {"", ".", ".."} for part in path.split("/"))
            or "\\" in path
        ):
            raise RepositoryAccessError("The imported rule-file path is invalid.")
        payload = self._get(
            f"/repos/{repository}/contents/{quote(path, safe='/')}?ref={revision}"
        )
        if not isinstance(payload, dict) or payload.get("encoding") != "base64":
            raise RepositoryAccessError("The complete referenced rule file was not returned.")
        content = payload.get("content")
        if not isinstance(content, str):
            raise RepositoryAccessError("The referenced rule file has no readable content.")
        try:
            document = json.loads(base64.b64decode("".join(content.split()), validate=True))
        except (ValueError, binascii.Error, UnicodeError, RecursionError) as exc:
            raise RepositoryAccessError(
                "The referenced rule file is not valid complete JSON."
            ) from exc
        rules = document.get("rules") if isinstance(document, dict) else None
        if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
            raise RepositoryAccessError(
                "The referenced file does not contain a complete rule list."
            )
        return rules

    def read_sources(self, repository: str, revision: str) -> dict[str, str]:
        """Read a complete pinned archive once, without executing or extracting its files."""
        repository = self._repository(repository)
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise RepositoryAccessError("The search revision must be a full commit hash.")
        token = os.environ.get("POLICY_SOURCE_GITHUB_TOKEN", "").strip()
        if not token:
            raise RepositoryAccessError("Repository read access is not configured.")
        request = Request(
            f"https://api.github.com/repos/{repository}/tarball/{revision}",
            headers={"Authorization": f"Bearer {token}", "User-Agent": "policy-source-comparison"},
            method="GET",
        )
        opener = build_opener(_NoRedirect())
        try:
            try:
                response = opener.open(request, timeout=30)
            except HTTPError as redirect:
                if redirect.code != 302:
                    raise
                location = redirect.headers.get("Location", "")
                parsed = urlsplit(location)
                if (
                    parsed.scheme != "https" or parsed.hostname != "codeload.github.com"
                    or parsed.port not in (None, 443) or parsed.username or parsed.password
                    or parsed.fragment
                ):
                    raise RepositoryAccessError(
                        "Repository archive redirect was not approved."
                    ) from None
                # GitHub issues the archive URL; never forward the API credential to it.
                response = opener.open(Request(location, method="GET"), timeout=30)
            with response:
                return decode_source_archive(response)
        except RepositoryAccessError:
            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            raise RepositoryAccessError("Complete repository archive is unavailable.") from None


class _SizeLimitedReader(io.BufferedIOBase):
    """Count streaming reads so a large archive cannot bypass a complete-read limit."""

    def __init__(self, stream: Any, limit: int, description: str):
        self.stream = stream
        self.remaining = limit
        self.description = description

    def read(self, size: int | None = -1) -> bytes:
        count = self.remaining + 1 if size is None or size < 0 else min(size, self.remaining + 1)
        data: bytes = self.stream.read(count)
        self.remaining -= len(data)
        if self.remaining < 0:
            raise RepositoryAccessError(f"Complete repository archive exceeds {self.description}.")
        return data


def decode_source_archive(compressed: Any) -> dict[str, str]:
    """Apply explicit whole-archive limits; never return a partially read corpus."""
    sources: dict[str, str] = {}
    total_source_bytes = 0
    stream = io.BytesIO(compressed) if isinstance(compressed, bytes) else compressed
    try:
        bounded = _SizeLimitedReader(stream, MAX_ARCHIVE_DOWNLOAD_BYTES, "the download limit")
        with gzip.GzipFile(fileobj=bounded) as zipped:
            expanded = _SizeLimitedReader(
                zipped, MAX_ARCHIVE_EXPANDED_BYTES, "the expanded-size limit",
            )
            with tarfile.open(fileobj=expanded, mode="r|") as archive:
                for member in archive:
                    path = member.name.partition("/")[2]
                    if not path or member.isdir():
                        continue
                    if (
                        member.name.startswith("/") or "\\" in path
                        or any(part in {"", ".", ".."} for part in path.split("/"))
                    ):
                        raise RepositoryAccessError("Repository archive contains an invalid path.")
                    if not path.lower().endswith(
                        (".json", ".sql", ".ts", ".tsx", ".smt", ".smt2", ".axiom", ".axioms")
                    ):
                        continue
                    if not member.isfile() or path in sources:
                        raise RepositoryAccessError(
                            "Source archive contains linked or duplicate files."
                        )
                    if member.size > MAX_SOURCE_FILE_BYTES:
                        raise RepositoryAccessError(
                            "A complete source file exceeds the file-size limit."
                        )
                    total_source_bytes += member.size
                    if total_source_bytes > MAX_SOURCE_CORPUS_BYTES:
                        raise RepositoryAccessError(
                            "Complete source files exceed the source-corpus limit."
                        )
                    source_stream = archive.extractfile(member)
                    if source_stream is None:
                        raise RepositoryAccessError("A complete source file could not be read.")
                    with source_stream:
                        raw = source_stream.read(MAX_SOURCE_FILE_BYTES + 1)
                    if len(raw) != member.size:
                        raise RepositoryAccessError("A source file was not returned completely.")
                    sources[path] = raw.decode("utf-8")
            # Validate the gzip footer as well as the tar members before returning any files.
            while expanded.read(65_536):
                pass
    except (OSError, EOFError, tarfile.TarError, UnicodeError, zlib.error):
        raise RepositoryAccessError(
            "Repository archive is incomplete or not readable text."
        ) from None
    return sources
