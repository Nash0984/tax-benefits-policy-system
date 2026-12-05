"""State SNAP gross limits seeded from the USDA FNS broad-based categorical eligibility table."""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from policy_system.repository import verify_parameter_against_quote
from policy_system.seed_repository import SeedSqlMemoryRepository

REPO = SeedSqlMemoryRepository()
RECORDED = datetime(2026, 12, 5, tzinfo=UTC)


def _limit(jurisdiction: str, as_of: date = date(2026, 12, 5)):
    resolved = REPO.resolve_parameters(
        jurisdiction=jurisdiction, as_of=as_of,
        keys_and_dimensions=[("snap_gross_limit_bps", "default")], as_of_recorded=RECORDED,
    )
    return resolved[("snap_gross_limit_bps", "default")]


@pytest.mark.parametrize(
    ("state", "bps"),
    [
        ("ak", 20000), ("co", 20000), ("ia", 16000), ("il", 16500), ("nj", 18500),
        ("tx", 16500), ("vt", 18500),
    ],
)
def test_state_limit_comes_from_its_own_fns_row(state: str, bps: int) -> None:
    limit = _limit(state)
    assert (limit.jurisdiction_code, limit.value_int) == (state, bps)
    assert "federal poverty" not in limit.source_quote.lower()
    assert limit.source_quote.endswith(f"{bps // 100}%")


def test_every_seeded_state_limit_is_attested_by_its_quote() -> None:
    states = [
        p for p in REPO.list_parameter_versions()
        if p.param_key == "snap_gross_limit_bps" and p.jurisdiction_code not in {"us"}
    ]
    assert len(states) >= 30
    for param in states:
        assert verify_parameter_against_quote(param)[0], param.jurisdiction_code


def test_states_without_a_usable_single_fns_row_keep_the_federal_default() -> None:
    # Arkansas has two tiers; Alabama's row equals the 130 percent federal default.
    for state in ("ar", "al"):
        if state in REPO.jurisdictions:
            assert _limit(state).jurisdiction_code == "us"
