"""The quote audit looks for a figure's number in its quote, except for yes or no figures."""

from __future__ import annotations

from datetime import date

from policy_system.decide_eligibility.rules.staleness import audit_sql_parameter_windows
from policy_system.stored_records.repository_models import (
    ParameterRecord,
    compute_sha256_hex,
    verify_parameter_against_quote,
)
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

SEED = SeedSqlMemoryRepository(apply_rules_jawn=False)
NUMBER_FREE_QUOTE = (
    "Original photo identification (ID) for the taxpayer (and spouse, if married filing jointly)"
)


def _row_with(quote: str, *, value_int: int, unit: str) -> ParameterRecord:
    template = next(row for row, _, _, _, end in SEED.parameters if end is None)
    return template.model_copy(
        update={
            "value_int": value_int,
            "unit": unit,
            "source_quote": quote,
            "quote_sha256": compute_sha256_hex(quote),
        }
    )


def test_a_yes_or_no_figure_passes_with_a_quote_that_has_no_number() -> None:
    verified, _ = verify_parameter_against_quote(
        _row_with(NUMBER_FREE_QUOTE, value_int=1, unit="boolean_int")
    )
    assert verified
    verified, _ = verify_parameter_against_quote(
        _row_with(NUMBER_FREE_QUOTE, value_int=0, unit="boolean_int")
    )
    assert verified


def test_a_yes_or_no_figure_still_needs_its_quote_hash_and_a_quote() -> None:
    wrong_hash = _row_with(NUMBER_FREE_QUOTE, value_int=1, unit="boolean_int").model_copy(
        update={"quote_sha256": "0" * 64}
    )
    verified, reason = verify_parameter_against_quote(wrong_hash)
    assert not verified
    assert "quote_sha256 mismatch" in reason
    verified, _ = verify_parameter_against_quote(_row_with("", value_int=1, unit="boolean_int"))
    assert not verified


def test_an_integer_figure_still_fails_when_its_number_is_missing() -> None:
    for value_int, unit in ((250000, "cents"), (1500, "bps"), (35, "count"), (60, "months")):
        verified, reason = verify_parameter_against_quote(
            _row_with(NUMBER_FREE_QUOTE, value_int=value_int, unit=unit)
        )
        assert not verified, (value_int, unit)
        assert "not found in source_quote" in reason


def test_an_integer_figure_passes_when_its_number_is_in_the_quote() -> None:
    verified, _ = verify_parameter_against_quote(
        _row_with("The credit may not exceed $2,500 in any year.", value_int=250000, unit="cents")
    )
    assert verified


def test_the_vita_photo_id_row_holds_the_irs_sentence_and_passes_the_audit() -> None:
    row = next(
        r
        for r, _, _, _, end in SEED.parameters
        if end is None and r.param_key == "doc_vita_unexpired_photo_id_required"
    )
    assert row.source_quote == NUMBER_FREE_QUOTE
    assert "45-day" not in row.source_quote
    assert audit_sql_parameter_windows(SEED, date(2026, 12, 1)).unverified_count == 0
