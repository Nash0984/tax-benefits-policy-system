"""Navigator figures kept over rules jawn's copy are listed, and each entry is temporary.

The Navigator should use rules jawn's figures. Where the Navigator checked a figure at its source
after rules jawn's copy and they differ, it keeps its own only while the figure is listed in
NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN with its source and date. Once rules jawn records the same
figure, this test fails so the entry is removed, and db-sync prints a line for the latest release.
"""

from __future__ import annotations

from datetime import date, timedelta

from policy_system.persistence.rules_jawn_figures import (
    NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN,
    RulesJawnFigure,
    checked_more_recently,
    entries_rules_jawn_now_agrees_with,
    load_pinned_figures,
)
from policy_system.persistence.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
CURRENT = [row for row, _, _, _, end in REPO.parameters if end is None]
PINNED = {(f.rule_id, f.effective_from): f for f in load_pinned_figures()}


def test_each_entry_still_differs_from_rules_jawn_and_the_navigator_holds_it() -> None:
    for entry in NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN:
        figure = PINNED[(entry.rule_id, entry.effective_from)]
        assert figure.value != entry.value, (
            f"rules jawn now agrees with {entry.rule_id} from {entry.effective_from}; remove the entry"
        )
        row = next(
            r for r in CURRENT
            if (figure.jurisdiction_code, figure.param_key, figure.dimension, r.effective_from)
            == (r.jurisdiction_code, r.param_key, r.dimension, entry.effective_from)
        )
        assert (row.value_int, row.checked_date) == (entry.value, entry.checked)
        assert checked_more_recently(row, figure)


def test_an_unlisted_figure_follows_rules_jawn_whatever_its_check_date() -> None:
    entry = NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN[0]
    figure = PINNED[(entry.rule_id, entry.effective_from)]
    other = next(
        f for (rule_id, _), f in PINNED.items()
        if rule_id not in {e.rule_id for e in NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN} and f.rules_jawn_unit == "cents"
    )
    row = next(
        r for r in CURRENT
        if (r.jurisdiction_code, r.param_key, r.dimension, r.effective_from)
        == (other.jurisdiction_code, other.param_key, other.dimension, other.effective_from)
    ).model_copy(update={"value_int": other.navigator_value("cents") + 100, "checked_date": figure.checked_date + timedelta(days=30)})
    assert not checked_more_recently(row, other)


def test_a_release_that_agrees_with_an_entry_is_reported() -> None:
    entry = NAVIGATOR_CHECKS_AHEAD_OF_RULES_JAWN[0]
    figure = PINNED[(entry.rule_id, entry.effective_from)]
    agreeing = RulesJawnFigure(**{**figure.__dict__, "value": entry.value, "checked_date": date(2027, 1, 5)})
    assert entries_rules_jawn_now_agrees_with([agreeing]) == [f"{entry.rule_id} from {entry.effective_from}"]
    assert entries_rules_jawn_now_agrees_with([figure]) == []
