"""Writes the current chapters and figures as the CSV tables in `exports/`.

`exports/cms_policy_chapters.csv` and `exports/cms_policy_parameters.csv` hold every current
chapter and figure the Navigator serves, for a content system or a spreadsheet. They were copied
once from the December 11 package and then went stale: the SNAP homeless shelter deduction still
read $143 there after migration 018 set $198.99 and $205.66. `policy-system export-cms-tables`
writes them again from the seed repository, which applies the same migrations and rules jawn
figures as `db-sync`, and a test checks that the files match.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

CHAPTERS_FILE = "cms_policy_chapters.csv"
PARAMETERS_FILE = "cms_policy_parameters.csv"
CHAPTER_COLUMNS = (
    "Name",
    "Slug",
    "Program",
    "Jurisdiction",
    "Citation",
    "Effective From",
    "Effective To",
    "Public Summary",
    "Practitioner Guide",
    "Verbatim Authority",
    "Source URL",
)
PARAMETER_COLUMNS = (
    "Name",
    "Slug",
    "Jurisdiction",
    "Parameter Key",
    "Dimension",
    "Integer Value",
    "Unit",
    "Citation",
    "Source Quote",
    "Quote SHA256",
    "Source URL",
    "Effective From",
    "Effective To",
)


def _to_csv(columns: tuple[str, ...], rows: list[list[str]]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    writer.writerows(rows)
    return buffer.getvalue()


def chapters_table(repo: SeedSqlMemoryRepository) -> str:
    """Every current chapter, sorted by jurisdiction, program, slug and start date."""
    current = sorted(
        (chapter for chapter, _start, end in repo.chapters if end is None),
        key=lambda c: (c.jurisdiction_code.upper(), c.program, c.slug, c.effective_from),
    )
    rows = [
        [
            c.title,
            c.slug,
            c.program,
            c.jurisdiction_code.upper(),
            c.citation,
            c.effective_from.isoformat(),
            c.effective_to.isoformat() if c.effective_to else "",
            c.public_summary,
            c.practitioner_guide,
            c.verbatim_authority,
            c.source_url,
        ]
        for c in current
    ]
    return _to_csv(CHAPTER_COLUMNS, rows)


def parameters_table(repo: SeedSqlMemoryRepository) -> str:
    """Every current figure, sorted by jurisdiction, key, dimension and start date."""
    current = sorted(
        (
            (param, eff_from, eff_to)
            for param, eff_from, eff_to, _start, end in repo.parameters
            if end is None
        ),
        key=lambda row: (row[0].jurisdiction_code.upper(), row[0].param_key, row[0].dimension, row[1]),
    )
    rows = []
    for number, (p, eff_from, eff_to) in enumerate(current, start=1):
        jurisdiction = p.jurisdiction_code.upper()
        slug_tail = f"{p.jurisdiction_code}-{p.param_key}-{p.dimension}".replace("_", "-").replace(":", "-")
        rows.append(
            [
                f"{jurisdiction} {p.param_key} ({p.dimension})",
                f"param-{number}-{slug_tail}".lower(),
                jurisdiction,
                p.param_key,
                p.dimension,
                str(p.value_int),
                p.unit,
                p.citation,
                p.source_quote,
                p.quote_sha256,
                p.source_url,
                eff_from.isoformat(),
                eff_to.isoformat() if eff_to else "",
            ]
        )
    return _to_csv(PARAMETER_COLUMNS, rows)


def write_cms_tables(out_dir: Path, repo: SeedSqlMemoryRepository | None = None) -> tuple[int, int]:
    """Writes both tables into `out_dir` and returns the chapter and figure row counts."""
    source = repo or SeedSqlMemoryRepository()
    chapters = chapters_table(source)
    parameters = parameters_table(source)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / CHAPTERS_FILE).write_text(chapters, encoding="utf-8", newline="")
    (out_dir / PARAMETERS_FILE).write_text(parameters, encoding="utf-8", newline="")
    return sum(1 for _c, _s, end in source.chapters if end is None), sum(
        1 for *_rest, end in source.parameters if end is None
    )
