"""Applies the engine's correction migrations (016, 017, 018, 021, 022, 023, 027, 028, 029, 030, 031) to the in-memory seed repository.

PostgreSQL runs the migration files directly. The seed repository reads the same files, so both
stores hold the same corrected figures, quotes and links. Each corrected chapter is a new
bi-temporal version: the chapter version it replaces, and that version's parameter rows, stop
being current at CORRECTION_RECORDED_AT, and the new rows start there. Source address updates
(`UPDATE ... SET source_url = ... WHERE source_url = ...`) apply in place. Migration 021 replaces
single parameter rows (same chapter, value and dates) with a new quote, citation and address, the
way `db-sync` replaces a row with a rules jawn figure.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from policy_system.stored_records.repository import ParameterRecord, PolicyChapterRecord

ENGINE_CORRECTION_FILES = (
    "016_engine_figure_corrections.sql",
    "017_engine_source_quote_and_link_corrections.sql",
    "018_snap_homeless_shelter_deduction.sql",
    "021_navigator_quotes_match_rules_jawn.sql",
    "022_vita_photo_id_quote_matches_rules_jawn.sql",
    "023_actc_floor_and_chip_quotes_match_rules_jawn.sql",
    "027_ssi_income_exclusions_from_january_2025.sql",
    "028_snap_fy2026_amounts_alaska_hawaii_guam_virgin_islands.sql",
    "029_snap_gross_income_limits_virgin_islands_and_ohio.sql",
    "030_snap_gross_income_limit_quotes_from_the_usda_chart.sql",
    "031_dc_medicaid_parent_caretaker_limit_from_january_2026.sql",
    "032_arkansas_165_percent_limit_is_for_elderly_or_disabled_households.sql",
    "033_snap_utility_allowances_for_fy2027_from_each_agency.sql",
    "034_new_york_household_credit_for_the_earned_income_credit.sql",
    "035_medicare_savings_program_figures_by_year.sql",
    "036_ssi_state_supplements_by_year.sql",
    "037_state_income_tax_schedules_by_tax_year.sql",
    "038_maine_utility_allowances_until_its_next_rule_is_adopted.sql",
    "039_unemployment_figures_by_period_from_each_agency.sql",
    "040_paid_leave_figures_by_period_from_each_agency.sql",
    "041_state_median_income_by_fiscal_year.sql",
    "042_virgin_islands_gross_limit_start_date_is_not_confirmed.sql",
    "043_figure_quotes_in_the_sources_own_words.sql",
    "044_philadelphia_loop_2025_income_limits.sql",
    "045_chip_limits_by_child_age.sql",
    "046_ccdf_copay_cap_until_it_was_rescinded.sql",
    "047_nevada_medicaid_pregnancy_limit_by_period.sql",
    "056_utah_and_new_mexico_2027_unemployment_figures.sql",
    "057_savers_credit_limits_end_when_the_savers_match_starts.sql",
)
CORRECTION_RECORDED_AT = datetime(2026, 12, 12, tzinfo=UTC)
QUOTE_REPLACEMENT_RECORDED_AT = datetime(2026, 12, 19, tzinfo=UTC)
PERIOD_SPLIT_RECORDED_AT = datetime(2026, 12, 25, tzinfo=UTC)
DIMENSION_MOVE_RECORDED_AT = datetime(2026, 12, 26, tzinfo=UTC)
FIGURE_REPLACEMENT_RECORDED_AT = datetime(2026, 12, 26, tzinfo=UTC)
RETIRED_FIGURE_RECORDED_AT = datetime(2026, 12, 26, tzinfo=UTC)
YEARLY_FIGURE_RECORDED_AT = datetime(2026, 12, 26, tzinfo=UTC)
_QUOTE_REPLACEMENTS = re.compile(
    r"^\s*WITH\s+corrected\s*\([^)]*\)\s*AS\s*\(VALUES\s+(.*?)\)\s*,\s*closed\s+AS\b",
    re.IGNORECASE | re.DOTALL,
)
_PERIOD_SPLITS = re.compile(
    r"^\s*WITH\s+split_period\s*\([^)]*\)\s*AS\s*\(VALUES\s+(.*?)\)\s*,\s*closed\s+AS\b",
    re.IGNORECASE | re.DOTALL,
)
_DIMENSION_MOVES = re.compile(
    r"^\s*WITH\s+moved_dimension\s*\([^)]*\)\s*AS\s*\(VALUES\s+(.*?)\)\s*,\s*closed\s+AS\b",
    re.IGNORECASE | re.DOTALL,
)
_FIGURE_REPLACEMENTS = re.compile(
    r"^\s*WITH\s+replaced_figure\s*\([^)]*\)\s*AS\s*\(VALUES\s+(.*?)\)\s*,\s*closed\s+AS\b",
    re.IGNORECASE | re.DOTALL,
)
_RETIRED_FIGURES = re.compile(
    r"^\s*WITH\s+retired_figure\s*\([^)]*\)\s*AS\s*\(VALUES\s+(.*?)\)\s*UPDATE\b",
    re.IGNORECASE | re.DOTALL,
)
_YEARLY_FIGURES = re.compile(
    r"^\s*WITH\s+yearly_figure\s*\([^)]*\)\s*AS\s*\(VALUES\s+(.*?)\)\s*,\s*closed\s+AS\b",
    re.IGNORECASE | re.DOTALL,
)
_ADDED_FIGURES = re.compile(
    r"^\s*WITH\s+added_figure\s*\([^)]*\)\s*AS\s*\(VALUES\s+(.*?)\)\s*INSERT\b",
    re.IGNORECASE | re.DOTALL,
)
_SOURCE_URL_UPDATE = re.compile(
    r"^\s*UPDATE\s+(parameters|policy_chapters)\s+SET\s+source_url\s*=\s*'([^']*)'\s+"
    r"WHERE\s+source_url\s*=\s*'([^']*)'\s*$",
    re.IGNORECASE,
)


def unquote_sql_literal(token: str) -> str:
    """A SQL string token without its quotes; an E'...' token also has its \\uXXXX escapes decoded."""
    from policy_system.stored_records.seed_repository import _unquote_sql_str

    return _unquote_sql_str(token)


class SeedFigureCorrectionsMixin:
    """Loads the engine's figure corrections on top of 002_seed_programs.sql."""

    if TYPE_CHECKING:
        chapters: list[tuple[PolicyChapterRecord, datetime, datetime | None]]
        parameters: list[tuple[ParameterRecord, date, date | None, datetime, datetime | None]]

        def _load_seed_sql(self, sql_text: str, start_idx: int = 0) -> None: ...

    def _apply_engine_figure_corrections(self) -> None:
        from policy_system.settings import REPO_ROOT_DIR

        for name in ENGINE_CORRECTION_FILES:
            sql_text = (REPO_ROOT_DIR / "migrations" / name).read_text(encoding="utf-8")
            self._apply_chapter_versions(sql_text)
            self._apply_source_url_updates(sql_text)
            self._apply_quote_replacements(sql_text)
            self._apply_period_splits(sql_text)
            self._apply_dimension_moves(sql_text)
            self._apply_figure_replacements(sql_text)
            self._apply_yearly_figures(sql_text)
            self._apply_retired_figures(sql_text)
            self._apply_added_figures(sql_text)

    def _apply_quote_replacements(self, sql_text: str) -> None:
        """Replaces current parameter rows by a new row with the quote, citation and address of
        each `corrected` tuple; a row that already matches stays as it is."""
        from policy_system.stored_records.repository_models import compute_sha256_hex
        from policy_system.stored_records.seed_repository import (
            _parse_daterange,
            _split_sql_statements,
            _split_sql_tuples,
        )

        for statement in _split_sql_statements(sql_text):
            match = _QUOTE_REPLACEMENTS.match(statement)
            if match is None:
                continue
            for token_row in _split_sql_tuples(match.group(1)):
                fields = [unquote_sql_literal(token) for token in token_row]
                jurisdiction, key, dimension, period, citation, quote, url, checked, sha = fields
                if compute_sha256_hex(quote) != sha:
                    raise ValueError(f"Migration quote_sha256 mismatch on ({jurisdiction}, {key}, {dimension})")
                series = (jurisdiction, key, dimension)
                dates = _parse_daterange(period)
                changes = {
                    "citation": citation,
                    "source_quote": quote,
                    "source_url": url,
                    "checked_date": date.fromisoformat(checked),
                    "quote_sha256": sha,
                }
                for index in self._current_rows_to_replace(series, dates, (sha, citation, url)):
                    self._replace_parameter_row(index, changes)

    def _apply_period_splits(self, sql_text: str) -> None:
        """Splits each current row of a `split_period` tuple's series and old period in two: the
        first period takes the tuple's figure, quote, citation and address, and the second keeps
        the row as it was. A series with no current row for the old period is left alone."""
        from policy_system.stored_records.repository_models import compute_sha256_hex
        from policy_system.stored_records.seed_repository import (
            _parse_daterange,
            _split_sql_statements,
            _split_sql_tuples,
        )

        for statement in _split_sql_statements(sql_text):
            match = _PERIOD_SPLITS.match(statement)
            if match is None:
                continue
            for token_row in _split_sql_tuples(match.group(1)):
                fields = [unquote_sql_literal(token) for token in token_row]
                jurisdiction, key, dimension, old, first, second, value, citation, quote, url, checked, sha = fields
                if compute_sha256_hex(quote) != sha:
                    raise ValueError(f"Migration quote_sha256 mismatch on ({jurisdiction}, {key}, {dimension})")
                old_dates = _parse_daterange(old)
                first_from, first_to = _parse_daterange(first)
                second_from, second_to = _parse_daterange(second)
                for index, (param, eff_from, eff_to, start, end) in enumerate(list(self.parameters)):
                    if end is not None or (param.jurisdiction_code, param.param_key, param.dimension) != (
                        jurisdiction,
                        key,
                        dimension,
                    ) or (eff_from, eff_to) != old_dates:
                        continue
                    self.parameters[index] = (param, eff_from, eff_to, start, PERIOD_SPLIT_RECORDED_AT)
                    first_row = param.model_copy(
                        update={
                            "param_id": f"param-{len(self.parameters)}",
                            "value_int": int(value),
                            "citation": citation,
                            "source_quote": quote,
                            "source_url": url,
                            "checked_date": date.fromisoformat(checked),
                            "quote_sha256": sha,
                            "effective_from": first_from,
                            "effective_to": first_to,
                        }
                    )
                    self.parameters.append((first_row, first_from, first_to, PERIOD_SPLIT_RECORDED_AT, None))
                    second_row = param.model_copy(
                        update={
                            "param_id": f"param-{len(self.parameters)}",
                            "effective_from": second_from,
                            "effective_to": second_to,
                        }
                    )
                    self.parameters.append((second_row, second_from, second_to, PERIOD_SPLIT_RECORDED_AT, None))

    def _apply_dimension_moves(self, sql_text: str) -> None:
        """Moves each current row of a `moved_dimension` tuple's series and period to the tuple's new
        dimension, with its quote, citation and address. The figure stays as it was. A series with
        no current row under the old dimension is left alone."""
        from policy_system.stored_records.repository_models import compute_sha256_hex
        from policy_system.stored_records.seed_repository import (
            _parse_daterange,
            _split_sql_statements,
            _split_sql_tuples,
        )

        for statement in _split_sql_statements(sql_text):
            match = _DIMENSION_MOVES.match(statement)
            if match is None:
                continue
            for token_row in _split_sql_tuples(match.group(1)):
                fields = [unquote_sql_literal(token) for token in token_row]
                jurisdiction, key, old_dim, new_dim, period, citation, quote, url, checked, sha = fields
                if compute_sha256_hex(quote) != sha:
                    raise ValueError(f"Migration quote_sha256 mismatch on ({jurisdiction}, {key}, {old_dim})")
                dates = _parse_daterange(period)
                for index, (param, eff_from, eff_to, start, end) in enumerate(list(self.parameters)):
                    if end is not None or (param.jurisdiction_code, param.param_key, param.dimension) != (
                        jurisdiction,
                        key,
                        old_dim,
                    ) or (eff_from, eff_to) != dates:
                        continue
                    self.parameters[index] = (param, eff_from, eff_to, start, DIMENSION_MOVE_RECORDED_AT)
                    moved = param.model_copy(
                        update={
                            "param_id": f"param-{len(self.parameters)}",
                            "dimension": new_dim,
                            "citation": citation,
                            "source_quote": quote,
                            "source_url": url,
                            "checked_date": date.fromisoformat(checked),
                            "quote_sha256": sha,
                        }
                    )
                    self.parameters.append((moved, eff_from, eff_to, DIMENSION_MOVE_RECORDED_AT, None))

    def _apply_figure_replacements(self, sql_text: str) -> None:
        """Replaces each current row of a `replaced_figure` tuple's series and period whose figure
        differs by a new row with the tuple's figure, quote, citation and address. Runs after the
        period splits of the same file, so it can correct one part of a split row."""
        from policy_system.stored_records.repository_models import compute_sha256_hex
        from policy_system.stored_records.seed_repository import (
            _parse_daterange,
            _split_sql_statements,
            _split_sql_tuples,
        )

        for statement in _split_sql_statements(sql_text):
            match = _FIGURE_REPLACEMENTS.match(statement)
            if match is None:
                continue
            for token_row in _split_sql_tuples(match.group(1)):
                fields = [unquote_sql_literal(token) for token in token_row]
                jurisdiction, key, dimension, period, value, citation, quote, url, checked, sha = fields
                if compute_sha256_hex(quote) != sha:
                    raise ValueError(f"Migration quote_sha256 mismatch on ({jurisdiction}, {key}, {dimension})")
                dates = _parse_daterange(period)
                for index, (param, eff_from, eff_to, start, end) in enumerate(list(self.parameters)):
                    if end is not None or (param.jurisdiction_code, param.param_key, param.dimension) != (
                        jurisdiction,
                        key,
                        dimension,
                    ) or (eff_from, eff_to) != dates or param.value_int == int(value):
                        continue
                    self.parameters[index] = (param, eff_from, eff_to, start, FIGURE_REPLACEMENT_RECORDED_AT)
                    replacement = param.model_copy(
                        update={
                            "param_id": f"param-{len(self.parameters)}",
                            "value_int": int(value),
                            "citation": citation,
                            "source_quote": quote,
                            "source_url": url,
                            "checked_date": date.fromisoformat(checked),
                            "quote_sha256": sha,
                        }
                    )
                    self.parameters.append(
                        (replacement, eff_from, eff_to, FIGURE_REPLACEMENT_RECORDED_AT, None)
                    )

    def _apply_retired_figures(self, sql_text: str) -> None:
        """Ends each current row of a `retired_figure` tuple's series and period, a figure the
        jurisdiction no longer has or that another figure now holds."""
        from policy_system.stored_records.seed_repository import (
            _parse_daterange,
            _split_sql_statements,
            _split_sql_tuples,
        )

        for statement in _split_sql_statements(sql_text):
            match = _RETIRED_FIGURES.match(statement)
            if match is None:
                continue
            for token_row in _split_sql_tuples(match.group(1)):
                jurisdiction, key, dimension, period = [unquote_sql_literal(token) for token in token_row]
                dates = _parse_daterange(period)
                for index, (param, eff_from, eff_to, start, end) in enumerate(list(self.parameters)):
                    if end is None and (param.jurisdiction_code, param.param_key, param.dimension) == (
                        jurisdiction,
                        key,
                        dimension,
                    ) and (eff_from, eff_to) == dates:
                        self.parameters[index] = (param, eff_from, eff_to, start, RETIRED_FIGURE_RECORDED_AT)

    def _apply_yearly_figures(self, sql_text: str) -> None:
        """Replaces each current row of a `yearly_figure` tuple's series and old period, a figure
        held for several years, by one row for each of its tuples: each year's own period, figure,
        quote, citation and address. A series with no current row for the old period is left alone."""
        from policy_system.stored_records.repository_models import compute_sha256_hex
        from policy_system.stored_records.seed_repository import (
            _parse_daterange,
            _split_sql_statements,
            _split_sql_tuples,
        )

        for statement in _split_sql_statements(sql_text):
            match = _YEARLY_FIGURES.match(statement)
            if match is None:
                continue
            years: dict[tuple[str, str, str, tuple[date, date | None]], list[list[str]]] = {}
            for token_row in _split_sql_tuples(match.group(1)):
                fields = [unquote_sql_literal(token) for token in token_row]
                jurisdiction, key, dimension, old, *_rest, sha = fields
                if compute_sha256_hex(fields[7]) != sha:
                    raise ValueError(f"Migration quote_sha256 mismatch on ({jurisdiction}, {key}, {dimension})")
                years.setdefault((jurisdiction, key, dimension, _parse_daterange(old)), []).append(fields)
            for (jurisdiction, key, dimension, old_dates), rows in years.items():
                for index, (param, eff_from, eff_to, start, end) in enumerate(list(self.parameters)):
                    if end is not None or (param.jurisdiction_code, param.param_key, param.dimension) != (
                        jurisdiction,
                        key,
                        dimension,
                    ) or (eff_from, eff_to) != old_dates:
                        continue
                    self.parameters[index] = (param, eff_from, eff_to, start, YEARLY_FIGURE_RECORDED_AT)
                    for fields in rows:
                        _, _, _, _, period, value, citation, quote, url, checked, sha = fields
                        year_from, year_to = _parse_daterange(period)
                        year_row = param.model_copy(
                            update={
                                "param_id": f"param-{len(self.parameters)}",
                                "value_int": int(value),
                                "citation": citation,
                                "source_quote": quote,
                                "source_url": url,
                                "checked_date": date.fromisoformat(checked),
                                "quote_sha256": sha,
                                "effective_from": year_from,
                                "effective_to": year_to,
                            }
                        )
                        self.parameters.append((year_row, year_from, year_to, YEARLY_FIGURE_RECORDED_AT, None))

    def _apply_added_figures(self, sql_text: str) -> None:
        """Adds a row for each `added_figure` tuple, a series the jurisdiction had no row for, in
        the chapter of its current `like_param_key` row."""
        from policy_system.stored_records.repository_models import compute_sha256_hex
        from policy_system.stored_records.seed_repository import (
            _parse_daterange,
            _split_sql_statements,
            _split_sql_tuples,
        )

        for statement in _split_sql_statements(sql_text):
            match = _ADDED_FIGURES.match(statement)
            if match is None:
                continue
            for token_row in _split_sql_tuples(match.group(1)):
                fields = [unquote_sql_literal(token) for token in token_row]
                jurisdiction, key, dimension, unit, like_key, period, value, citation, quote, url, checked, sha = fields
                if compute_sha256_hex(quote) != sha:
                    raise ValueError(f"Migration quote_sha256 mismatch on ({jurisdiction}, {key}, {dimension})")
                like = next(
                    (
                        param
                        for param, _, _, _, end in self.parameters
                        if end is None and param.jurisdiction_code == jurisdiction and param.param_key == like_key
                    ),
                    None,
                )
                if like is None:
                    continue
                eff_from, eff_to = _parse_daterange(period)
                row = like.model_copy(
                    update={
                        "param_id": f"param-{len(self.parameters)}",
                        "param_key": key,
                        "dimension": dimension,
                        "unit": unit,
                        "value_int": int(value),
                        "citation": citation,
                        "source_quote": quote,
                        "source_url": url,
                        "checked_date": date.fromisoformat(checked),
                        "quote_sha256": sha,
                        "effective_from": eff_from,
                        "effective_to": eff_to,
                    }
                )
                self.parameters.append((row, eff_from, eff_to, YEARLY_FIGURE_RECORDED_AT, None))

    def _current_rows_to_replace(
        self,
        series: tuple[str, str, str],
        dates: tuple[date, date | None],
        wanted: tuple[str, str, str],
    ) -> list[int]:
        """Positions of the current rows of one series and period that do not yet hold `wanted`
        (quote hash, citation, address)."""
        return [
            index
            for index, (param, eff_from, eff_to, _start, end) in enumerate(self.parameters)
            if end is None
            and (param.jurisdiction_code, param.param_key, param.dimension) == series
            and (eff_from, eff_to) == dates
            and (param.quote_sha256, param.citation, param.source_url) != wanted
        ]

    def _replace_parameter_row(self, index: int, changes: dict[str, object]) -> None:
        param, eff_from, eff_to, start, _end = self.parameters[index]
        self.parameters[index] = (param, eff_from, eff_to, start, QUOTE_REPLACEMENT_RECORDED_AT)
        replacement = param.model_copy(update={"param_id": f"param-{len(self.parameters)}", **changes})
        self.parameters.append((replacement, eff_from, eff_to, QUOTE_REPLACEMENT_RECORDED_AT, None))

    def _apply_source_url_updates(self, sql_text: str) -> None:
        from policy_system.stored_records.seed_repository import _split_sql_statements

        for statement in _split_sql_statements(sql_text):
            match = _SOURCE_URL_UPDATE.match(statement)
            if match is None:
                continue
            table, new_url, old_url = match.groups()
            if table.lower() == "parameters":
                self.parameters = [
                    (
                        p.model_copy(update={"source_url": new_url}) if p.source_url == old_url else p,
                        eff_from,
                        eff_to,
                        start,
                        end,
                    )
                    for p, eff_from, eff_to, start, end in self.parameters
                ]
            else:
                self.chapters = [
                    (c.model_copy(update={"source_url": new_url}), start, end)
                    if c.source_url == old_url
                    else (c, start, end)
                    for c, start, end in self.chapters
                ]

    def _apply_chapter_versions(self, sql_text: str) -> None:
        chapter_count = len(self.chapters)
        parameter_count = len(self.parameters)
        self._load_seed_sql(sql_text, start_idx=parameter_count)

        replaced_ids: set[str] = set()
        for new_chapter, _, _ in self.chapters[chapter_count:]:
            for index, (old, start, end) in enumerate(self.chapters[:chapter_count]):
                if (
                    end is None
                    and old.slug == new_chapter.slug
                    and old.jurisdiction_code == new_chapter.jurisdiction_code
                    and old.effective_from == new_chapter.effective_from
                    and old.effective_to == new_chapter.effective_to
                ):
                    self.chapters[index] = (old, start, CORRECTION_RECORDED_AT)
                    replaced_ids.add(old.chapter_id)
        for index in range(chapter_count, len(self.chapters)):
            chapter, _, end = self.chapters[index]
            self.chapters[index] = (chapter, CORRECTION_RECORDED_AT, end)

        for index, (param, eff_from, eff_to, start, end) in enumerate(
            self.parameters[:parameter_count]
        ):
            if end is None and param.chapter_id in replaced_ids:
                self.parameters[index] = (param, eff_from, eff_to, start, CORRECTION_RECORDED_AT)
        for index in range(parameter_count, len(self.parameters)):
            param, eff_from, eff_to, _, end = self.parameters[index]
            self.parameters[index] = (param, eff_from, eff_to, CORRECTION_RECORDED_AT, end)
