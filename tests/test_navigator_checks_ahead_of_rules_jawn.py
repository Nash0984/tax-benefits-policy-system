"""Navigator figures kept over rules jawn's copy are listed, and each entry is temporary.

The Navigator should use rules jawn's figures. Where the Navigator checked a figure at its source
after rules jawn's copy and they differ, it keeps its own only while the figure is listed in
NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN with its source and date. Once rules jawn records the same
figure, this test fails so the entry is removed, and db-sync prints a line for the latest release.
"""

from __future__ import annotations

from datetime import date, timedelta

from policy_system.read_and_change_rules.rules_jawn_figures import (
    NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN,
    NavigatorCheckAhead,
    RulesJawnFigure,
    checked_more_recently,
    entries_rules_jawn_now_agrees_with,
    load_pinned_figures,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
CURRENT = [row for row, _, _, _, end in REPO.parameters if end is None]
PINNED = {(f.rule_id, f.effective_from): f for f in load_pinned_figures()}


def _row_for(figure: RulesJawnFigure):
    return next(
        r for r in CURRENT
        if (r.jurisdiction_code, r.param_key, r.dimension, r.effective_from)
        == (figure.jurisdiction_code, figure.param_key, figure.dimension, figure.effective_from)
    )


# A sample entry for the pinned Pennsylvania heating allowance, held at $1 more than rules jawn.
SAMPLE_FIGURE = PINNED[("register.hcsua-cents.default.pa", date(2025, 10, 1))]
SAMPLE = (
    NavigatorCheckAhead(
        SAMPLE_FIGURE.rule_id,
        SAMPLE_FIGURE.effective_from,
        SAMPLE_FIGURE.value + 100,
        "a sample source",
        SAMPLE_FIGURE.checked_date + timedelta(days=30),
    ),
)


def test_each_entry_still_differs_from_rules_jawn_and_the_navigator_holds_it() -> None:
    for entry in NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN:
        figure = PINNED[(entry.rule_id, entry.effective_from)]
        assert figure.value != entry.value, (
            f"rules jawn now agrees with {entry.rule_id} from {entry.effective_from}; remove the entry"
        )
        row = _row_for(figure)
        assert (row.value_int, row.checked_date) == (entry.value, entry.checked)
        assert checked_more_recently(row, figure)


def test_a_listed_figure_checked_later_is_kept_and_an_unlisted_one_follows_rules_jawn() -> None:
    entry = SAMPLE[0]
    row = _row_for(SAMPLE_FIGURE).model_copy(update={"value_int": entry.value, "checked_date": entry.checked})
    assert checked_more_recently(row, SAMPLE_FIGURE, SAMPLE)
    assert not checked_more_recently(row, SAMPLE_FIGURE, ())


def test_a_release_that_agrees_with_an_entry_is_reported() -> None:
    entry = SAMPLE[0]
    agreeing = RulesJawnFigure(**{**SAMPLE_FIGURE.__dict__, "value": entry.value, "checked_date": date(2027, 1, 5)})
    assert entries_rules_jawn_now_agrees_with([agreeing], SAMPLE) == [f"{entry.rule_id} from {entry.effective_from}"]
    assert entries_rules_jawn_now_agrees_with([SAMPLE_FIGURE], SAMPLE) == []
