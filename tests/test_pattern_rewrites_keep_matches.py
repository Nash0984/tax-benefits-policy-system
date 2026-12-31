"""The rewritten text patterns match exactly what the old patterns matched, in linear time.

Each old pattern is kept here as a literal string. Hand-written cases and seeded random
strings built from the characters each pattern cares about must give the same result from
the old and the new pattern. A long input that made the old pattern backtrack once per
character must finish quickly with the new one.
"""

from __future__ import annotations

import random
import re
import time

import pytest

from policy_system.check_documents.repository_document_rules import (
    _INSERT_HEADER_RE,
    _ON_CONFLICT_TAIL_RE,
)
from policy_system.decide_eligibility.rules.staleness import _CFR_CITATION_RX
from policy_system.read_and_change_rules.chat_llm_clients import _LEADING_CITE_TAGS
from policy_system.read_and_change_rules.chat_models import _SSN_PATTERN
from policy_system.work_a_case.notices.glossary_readability import is_case_sensitive_match_token

OLD_SSN = re.compile(r"(?:\b\d{3}-\d{2}-\d{4}\b|\bssn\s*[:=#]?\s*\d{9}\b)", re.IGNORECASE)
OLD_CITE = re.compile(r"^((?:\[cite:[a-z0-9-]+\]\s*)+)(.*)$")
OLD_CFR = re.compile(r"\b(\d+)\s+C\.?F\.?R\.?\s*(?:Part\s*(\d+)|sec. *\s*(\d+)\.(\d+))", re.IGNORECASE)
OLD_CASE_TOKEN = re.compile(r"[a-z][A-Z]|[A-Z]{2,}[a-z]")
OLD_INSERT = re.compile(
    r"^\s*INSERT\s+INTO\s+([a-z_]+)\s*(?:\([^)]*\))?\s*VALUES\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
OLD_ON_CONFLICT = re.compile(r"\s+ON\s+CONFLICT\b[^']*$", re.IGNORECASE)


def _random_texts(pieces: list[str], seed: int, count: int = 3000, max_len: int = 12) -> list[str]:
    rng = random.Random(seed)
    return ["".join(rng.choice(pieces) for _ in range(rng.randint(0, max_len))) for _ in range(count)]


def _span(match: re.Match[str] | None) -> tuple[int, int] | None:
    return match.span() if match else None


def test_ssn_pattern_finds_the_same_spans() -> None:
    cases = [
        "123-45-6789", "SSN 123456789", "ssn:123456789", "ssn = 123456789", "SSN#  123456789",
        "ssn :: 123456789", "ssn123456789", "my ssn is 123456789", "ssn 12345678", "xssn 123456789",
    ]
    pieces = ["ssn", "SSN", " ", "\t", ":", "=", "#", "1", "123456789", "123-45-6789", "-", "a"]
    for text in cases + _random_texts(pieces, seed=30):
        assert _span(_SSN_PATTERN.search(text)) == _span(OLD_SSN.search(text)), text


def _cite_parts(pattern: re.Pattern[str], text: str) -> tuple[str, str] | None:
    match = pattern.match(text)
    if match is None:
        return None
    return match.group(1).strip(), (match.group(2) or "").strip()


def test_leading_cite_tags_split_the_same_way() -> None:
    cases = [
        "[cite:snap-1]", "[cite:snap-1] [cite:tanf-2] Rest of it.", "[cite:a]Rest", "[cite:a]   ",
        "Text [cite:a]", "[cite:A] upper", "[cite:a][cite:b]  x  y",
    ]
    pieces = ["[cite:", "a", "z", "0", "-", "]", " ", "\t", "x", "[cite:ab-1]", "."]
    for text in cases + _random_texts(pieces, seed=719):
        assert _cite_parts(_LEADING_CITE_TAGS, text) == _cite_parts(OLD_CITE, text), text


def _groups(match: re.Match[str] | None) -> tuple[object, ...] | None:
    return (match.span(), match.groups()) if match else None


def test_cfr_citation_pattern_finds_the_same_groups() -> None:
    cases = [
        "7 CFR Part 273", "7 C.F.R. sec. 273.9", "42 CFR sec.  435.4", "7 cfr secx 273.10",
        "7 CFR sec 273.2", "26 C.F.R.Part 1", "7  CFR   sec.   273.9",
    ]
    pieces = ["7", "42", " ", "\t", "C", "F", "R", ".", "Part", "sec", "sec.", "273", "9", "x"]
    for text in cases + _random_texts(pieces, seed=29, max_len=14):
        assert _groups(_CFR_CITATION_RX.search(text)) == _groups(OLD_CFR.search(text)), text


def test_case_sensitive_token_check_gives_the_same_answer() -> None:
    cases = ["SNAP", "SNAPed", "eBay", "iPhone", "Medicaid", "ABAWDs", "abc", "ABCDEFg", "A1b"]
    pieces = ["A", "B", "a", "b", "1", "_"]
    for tok in cases + _random_texts(pieces, seed=91):
        assert is_case_sensitive_match_token(tok) == (
            (tok.isupper() and any(ch.isalpha() for ch in tok)) or bool(OLD_CASE_TOKEN.search(tok))
        ), tok


def _insert_parts(pattern: re.Pattern[str], text: str, *, strip_rest: bool) -> tuple[str, str] | None:
    match = pattern.match(text)
    if match is None:
        return None
    rest = match.group(2).lstrip() if strip_rest else match.group(2)
    return match.group(1), rest


def test_insert_header_and_on_conflict_tail_parse_the_same_rows() -> None:
    cases = [
        "INSERT INTO rules (a, b) VALUES ('x', 'y')",
        "  insert into rules VALUES\n ('x')",
        "INSERT INTO rules(a)VALUES('x') ON CONFLICT (rule_id) DO NOTHING",
        "INSERT INTO rules (a) VALUES ('on conflict') ON CONFLICT DO NOTHING",
        "INSERT INTO rules (a) VALUES ('x')  \n ON  CONFLICT (a) DO UPDATE SET a = 'b'",
        "INSERT INTO rulesVALUES ('x')",
    ]
    pieces = ["INSERT", "INTO", " ", "\n", "rules", "(a)", "(", ")", "VALUES", "'x'", "ON", "CONFLICT", ","]
    for text in cases + _random_texts(pieces, seed=313, max_len=14):
        new = _insert_parts(_INSERT_HEADER_RE, text, strip_rest=True)
        old = _insert_parts(OLD_INSERT, text, strip_rest=False)
        assert new == old, text
        if new is not None:
            assert _ON_CONFLICT_TAIL_RE.sub("", new[1]) == OLD_ON_CONFLICT.sub("", old[1]), text

    tail_pieces = [" ", "\t", "\n", "ON", "on", "CONFLICT", "x", "'", "(a)", "DO NOTHING"]
    for text in _random_texts(tail_pieces, seed=324, max_len=10):
        assert _ON_CONFLICT_TAIL_RE.sub("", text) == OLD_ON_CONFLICT.sub("", text), text


@pytest.mark.parametrize(
    ("pattern", "text", "mode"),
    [
        (_SSN_PATTERN, "ssn" + " " * 20_000 + "x", "search"),
        (_LEADING_CITE_TAGS, "[cite:a]" + " " * 20_000 + "\n", "match"),
        (_CFR_CITATION_RX, "7 CFR sec." + " " * 20_000 + "x", "search"),
        (re.compile(r"[a-z][A-Z]|[A-Z]{2}[a-z]"), "A" * 20_000 + "1", "search"),
        (_INSERT_HEADER_RE, "INSERT INTO t" + " " * 20_000 + "x", "match"),
        (_ON_CONFLICT_TAIL_RE, "x" + " " * 200_000 + "y", "search"),
    ],
)
def test_long_inputs_finish_in_linear_time(pattern: re.Pattern[str], text: str, mode: str) -> None:
    started = time.perf_counter()
    getattr(pattern, mode)(text)
    assert time.perf_counter() - started < 1.0
