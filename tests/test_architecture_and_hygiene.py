"""CI Guard: Enforces Screaming Architecture domain layout, naming consistency, single __version__, two-file SQL baseline, 7-bit plain-marks ASCII, agency_id naming, zero banned buzzwords, and zero secret-name leaks."""

from __future__ import annotations

import ast
import re
import tomllib
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from policy_system import __version__
from policy_system.interfaces.http_api import PolicyService, create_app_and_mcp
from policy_system.notices.translation_guard import verify_translation_preservation
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_ROOT = REPO_ROOT / "src" / "policy_system"

EXPECTED_DOMAIN_SUBPACKAGES = {
    "check_documents",
    "decide_eligibility",
    "interfaces",
    "notices",
    "partners",
    "persistence",
    "policy_sources",
    "quality_control",
    "rules_corpus",
    "screen_a_household",
    "security",
    "staff_workspace",
}

ALLOWED_ROOT_PY_FILES = {
    "__init__.py",
    "__main__.py",
    "settings.py",
}

TEXT_EXTENSIONS = {
    ".py",
    ".sql",
    ".yaml",
    ".yml",
    ".json",
    ".csv",
    ".html",
    ".svg",
    ".md",
    ".toml",
}

# research/ holds outside sources copied word for word (fetched pages, quotes, notes on
# them). Rewording those copies would change the evidence, so the wording and ASCII scans
# skip them. The "tenant" scan still covers research/.
RESEARCH_EVIDENCE = REPO_ROOT / "research"
# Rules jawn records are pinned byte for byte under a SHA-256 lock and quote their sources' characters.
PINNED_RULES_JAWN_RECORDS = REPO_ROOT / "rules-jawn" / "records"
# The rules jawn records read for legal status are pinned the same way, under their own lock.
PINNED_RULES_JAWN_LEGAL_STATUS_RECORDS = REPO_ROOT / "rules-jawn" / "legal-status-records"
# The exported chapter and figure tables copy each source quote as written (the section sign, curly
# quotes), as the pinned rules jawn records do; `policy-system export-cms-tables` writes them.
EXPORTED_CMS_TABLES = (REPO_ROOT / "exports" / "cms_policy_chapters.csv", REPO_ROOT / "exports" / "cms_policy_parameters.csv")

BANNED_BUZZWORDS = (
    "significant",
    "significantly",
    "robust",
    "comprehensive",
    "leverage",
    "leveraging",
    "leveraged",
    "leverages",
    "scoped",
    "precisely",
    "buildable",
    "utilize",
    "utilizing",
    "utilized",
    "utilizes",
    "holistic",
    "synergistic",
    "observatory",
)

BANNED_BUZZWORD_RX = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in BANNED_BUZZWORDS) + r")\b",
    flags=re.IGNORECASE,
)

# The vendored U.S. Web Design System package keeps its upstream file names and license text.
VENDORED_USWDS = PKG_ROOT / "static" / "uswds"

# Tool caches, installed packages, build output, and untracked user reference files are not
# authored application source, so repository hygiene checks do not read them.
SKIPPED_FOLDER_NAMES = frozenset(
    {
        ".cache",
        ".git",
        ".local",
        ".mypy_cache",
        ".pytest_cache",
        ".pythonlibs",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "attached_assets",
        "build",
        "dist",
        "node_modules",
        "venv",
    }
)


def _is_in_skipped_directory(path: Path) -> bool:
    return any(
        part in SKIPPED_FOLDER_NAMES or part.endswith(".egg-info")
        for part in path.relative_to(REPO_ROOT).parts
    )


FORBIDDEN_TENANT_RX = re.compile(r"tenant", flags=re.IGNORECASE)
VERSION_STAMPED_FILENAME_RX = re.compile(r"(?:^|[_-])v\d+(?:[._-]\d+)*(?:[_.-]|$)", flags=re.IGNORECASE)
ROWCOUNT_STAMPED_EXPORT_RX = re.compile(r"_\d{2,}\.(?:csv|json|svg)$", flags=re.IGNORECASE)


class ScreamingArchitectureAndHygieneGuardTests(unittest.TestCase):
    def test_screaming_architecture_domain_packages_and_asset_consolidation(self) -> None:
        # 1. Exact domain subpackages under src/policy_system/
        actual_subpackages = {
            d.name
            for d in PKG_ROOT.iterdir()
            if d.is_dir() and (d / "__init__.py").exists()
        }
        self.assertEqual(actual_subpackages, EXPECTED_DOMAIN_SUBPACKAGES)

        # 2. Zero stray flat modules at src/policy_system/ root
        root_py_files = {p.name for p in PKG_ROOT.glob("*.py")}
        self.assertEqual(root_py_files, ALLOWED_ROOT_PY_FILES)

        # 3. Single consolidated templates/ folder (zero split ui/ folder) and clean data/glossary/
        self.assertFalse((PKG_ROOT / "ui").exists())
        self.assertTrue((PKG_ROOT / "templates" / "glossary.html").is_file())
        self.assertTrue((PKG_ROOT / "data" / "glossary" / "manifest.json").is_file())
        self.assertTrue((PKG_ROOT / "data" / "glossary_subset.json").is_file())
        self.assertFalse((PKG_ROOT / "data" / "glossary_v4").exists())
        self.assertFalse((PKG_ROOT / "data" / "glossary_v4_subset.json").exists())

        # 4. The two-file SQL baseline, then only numbered, plainly named migrations
        sql_files = sorted(p.name for p in (REPO_ROOT / "migrations").glob("*.sql"))
        self.assertEqual(sql_files[:2], ["001_schema.sql", "002_seed_programs.sql"])
        numbers = [name[:3] for name in sql_files]
        self.assertEqual(len(numbers), len(set(numbers)), sql_files)
        for name in sql_files[2:]:
            self.assertRegex(name, r"^\d{3}_[a-z0-9_]+\.sql$")

    def test_zero_version_stamped_or_rowcount_stamped_filenames(self) -> None:
        offenders: list[str] = []
        for folder in ("src", "tests", "docs", "exports", "conformance", "migrations"):
            for path in sorted((REPO_ROOT / folder).rglob("*")):
                if _is_in_skipped_directory(path):
                    continue
                if path.is_relative_to(VENDORED_USWDS):
                    continue
                if VERSION_STAMPED_FILENAME_RX.search(path.name):
                    offenders.append(path.relative_to(REPO_ROOT).as_posix())
                if folder == "exports" and path.is_file() and ROWCOUNT_STAMPED_EXPORT_RX.search(path.name):
                    offenders.append(path.relative_to(REPO_ROOT).as_posix())
        self.assertEqual(offenders, [], f"Version- or count-stamped filenames detected: {offenders}")

    def test_single_canonical_version_and_zero_orphaned_modules(self) -> None:
        pyproject_data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject_data["project"]["version"], __version__)
        self.assertEqual(__version__, "5.1.0")

        repo = SeedSqlMemoryRepository()
        svc = PolicyService(repo)
        app, _ = create_app_and_mcp(lambda: svc)
        self.assertEqual(app.version, __version__)

        for doc_rel in ("README.md", "docs/architecture.md", "docs/statutory_scope_and_parity.md", "docs/product_positioning.md"):
            doc_txt = (REPO_ROOT / doc_rel).read_text(encoding="utf-8")
            self.assertIn(f"v{__version__}", doc_txt, f"Missing canonical version in {doc_rel}")

        # Verify every domain module in src/policy_system/<domain>/<mod>.py is imported somewhere in src/ or tests/
        all_imported: set[str] = set()
        for pyf in [*PKG_ROOT.rglob("*.py"), *(REPO_ROOT / "tests").rglob("*.py")]:
            tree = ast.parse(pyf.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        all_imported.add(alias.name)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    all_imported.add(node.module)
                    for alias in node.names:
                        all_imported.add(f"{node.module}.{alias.name}")

        orphaned: list[str] = []
        for subpkg in EXPECTED_DOMAIN_SUBPACKAGES:
            for mod_file in sorted((PKG_ROOT / subpkg).glob("*.py")):
                if mod_file.name == "__init__.py":
                    continue
                mod_qual = f"policy_system.{subpkg}.{mod_file.stem}"
                if not any(imp == mod_qual or imp.startswith(mod_qual + ".") for imp in all_imported):
                    orphaned.append(mod_qual)
        self.assertEqual(orphaned, [], f"Orphaned domain modules found: {orphaned}")

    def test_translation_guard_catches_dropped_numbers_and_citations(self) -> None:
        # Translation guard catches dropped numbers or citations
        self.assertEqual(
            verify_translation_preservation(
                "Household gross income exceeds $2,990.00 under 7 CFR sec. 273.9.",
                "Los ingresos brutos superan $2,990.00 segun 7 CFR sec. 273.9.",
            ),
            [],
        )
        issues = verify_translation_preservation(
            "Household gross income exceeds $2,990.00 under 7 CFR sec. 273.9.",
            "Los ingresos brutos superan el limite.",
        )
        self.assertEqual(len(issues), 2)

        # 4. /api/v1/workspaces serves the live tool cards from migration 014
        repo = SeedSqlMemoryRepository()
        svc = PolicyService(repo)
        app, _ = create_app_and_mcp(lambda: svc)
        client = TestClient(app)
        ws_resp = client.get("/api/v1/workspaces")
        self.assertEqual(ws_resp.status_code, 200)
        cards = ws_resp.json()
        self.assertEqual(cards, client.get("/api/v1/tasks").json())
        self.assertEqual(len(cards), 27)

    def test_zero_non_ascii_bytes_across_entire_repository(self) -> None:
        offenders: list[str] = []
        for path in sorted(REPO_ROOT.rglob("*")):
            if not path.is_file() or path.suffix not in TEXT_EXTENSIONS:
                continue
            if _is_in_skipped_directory(path):
                continue
            if (
                path.is_relative_to(VENDORED_USWDS)
                or path.is_relative_to(RESEARCH_EVIDENCE)
                or path.is_relative_to(PINNED_RULES_JAWN_RECORDS)
                or path.is_relative_to(PINNED_RULES_JAWN_LEGAL_STATUS_RECORDS)
                or path in EXPORTED_CMS_TABLES
            ):
                continue
            raw = path.read_bytes()
            bad_positions = [idx for idx, b in enumerate(raw) if b > 127]
            if bad_positions:
                rel = path.relative_to(REPO_ROOT).as_posix()
                offenders.append(f"{rel} ({len(bad_positions)} non-ASCII bytes, first at {bad_positions[0]})")
        self.assertEqual(offenders, [], "Non-ASCII bytes detected:\n" + "\n".join(offenders))

    def test_zero_legacy_agency_terminology_violations(self) -> None:
        offenders: list[str] = []
        this_file = Path(__file__).resolve()
        for path in sorted(REPO_ROOT.rglob("*")):
            if not path.is_file() or path.suffix not in TEXT_EXTENSIONS:
                continue
            if path.resolve() == this_file:
                continue
            if _is_in_skipped_directory(path):
                continue
            text = path.read_text(encoding="utf-8")
            m = FORBIDDEN_TENANT_RX.search(text)
            if m is not None:
                rel = path.relative_to(REPO_ROOT).as_posix()
                offenders.append(f"{rel}: matched {m.group(0)!r}")
        self.assertEqual(offenders, [], "Legacy identifier found:\n" + "\n".join(offenders))

    def test_zero_banned_buzzwords_in_code_sql_templates_and_docs(self) -> None:
        offenders: list[str] = []
        this_file = Path(__file__).resolve()
        for path in sorted(REPO_ROOT.rglob("*")):
            if not path.is_file() or path.suffix not in TEXT_EXTENSIONS:
                continue
            if path.resolve() == this_file:
                continue
            if "data/glossary/" in path.as_posix():
                # Upstream Glossary v4.0.0 schema JSONs are SHA-256 manifest-locked
                continue
            if path.name == "013_reference_data_files.sql":
                # Holds GitHub main's glossary rows, locked by their projection_sha256; the
                # plain-language entry that tells writers to replace "utilize" names the word.
                continue
            if _is_in_skipped_directory(path):
                continue
            if path.is_relative_to(RESEARCH_EVIDENCE):
                continue
            if path.is_relative_to(PINNED_RULES_JAWN_LEGAL_STATUS_RECORDS):
                # Byte-for-byte rules jawn records under a SHA-256 lock; they quote their sources.
                continue
            text = path.read_text(encoding="utf-8")
            m = BANNED_BUZZWORD_RX.search(text)
            if m is not None:
                rel = path.relative_to(REPO_ROOT).as_posix()
                offenders.append(f"{rel}: matched {m.group(0)!r}")
        self.assertEqual(offenders, [], "Banned buzzwords found:\n" + "\n".join(offenders))

    def test_chat_endpoints_never_expose_secret_api_key_env_var_names(self) -> None:
        repo = SeedSqlMemoryRepository()
        svc = PolicyService(repo)
        app, _ = create_app_and_mcp(lambda: svc)
        client = TestClient(app)

        forbidden_key_names = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY")

        st = client.get("/api/v1/chat/status")
        self.assertEqual(st.status_code, 200)
        for key_name in forbidden_key_names:
            self.assertNotIn(key_name, st.text)
        self.assertIn("supported_providers", st.json())

        chat_resp = client.post(
            "/api/v1/chat",
            json={
                "question": "What is the Pennsylvania SNAP gross income limit for a family of 3?",
                "jurisdiction": "pa",
                "as_of_date": "2026-12-07",
                "require_live_llm": True,
            },
        )
        for key_name in forbidden_key_names:
            self.assertNotIn(key_name, chat_resp.text)


    def test_zero_god_modules_over_1000_lines(self) -> None:
        oversized: list[str] = []
        for pyf in sorted(PKG_ROOT.rglob("*.py")):
            line_count = len(pyf.read_text(encoding="utf-8").splitlines())
            if line_count > 1000:
                oversized.append(f"{pyf.relative_to(REPO_ROOT).as_posix()} ({line_count} lines)")
        self.assertEqual(oversized, [], f"Source modules exceeding 1,000-line ceiling: {oversized}")

if __name__ == "__main__":
    unittest.main()
