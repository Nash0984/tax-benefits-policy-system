"""Changelog entries live one per file in changelog.d, so pull requests do not collide."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAGMENT = re.compile(r"^\+[a-z0-9]+(?:-[a-z0-9]+)*\.([a-z]+)\.md$")


def _types() -> set[str]:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["towncrier"]
    return {kind["directory"] for kind in config["type"]}


def test_every_changelog_entry_is_named_for_a_keep_a_changelog_section() -> None:
    types = _types()
    assert types == {"added", "changed", "deprecated", "removed", "fixed", "security"}
    for path in (ROOT / "changelog.d").iterdir():
        if path.name == ".gitkeep":
            continue
        match = FRAGMENT.match(path.name)
        assert match and match.group(1) in types, f"{path.name}: use +short-topic.<section>.md"
        assert path.read_text().strip(), f"{path.name} is empty"


def test_the_changelog_marks_where_towncrier_adds_a_release() -> None:
    text = (ROOT / "CHANGELOG.md").read_text()
    assert text.count("<!-- towncrier release notes start -->") == 1
    assert (
        text.index("## [Unreleased]")
        < text.index("<!-- towncrier release notes start -->")
        < text.index("## [5.1.0]")
    )
