"""State income tax schedules that the bracket model must hold as each jurisdiction prints them.

- Rates finer than a basis point: Ohio's 3.125% for 2025 and New Jersey's 5.525%.
- Rates and bracket counts by filing status: New Jersey's joint schedule has 8 brackets, single 7.
- A printed tax at a bracket's lower bound: Ohio's "$342.00 plus 2.750% of the amount in excess of
  $26,050" and "$2,394.32 plus 3.125% of the amount in excess of $100,000" (2025 IT 1040 booklet).
- A dependent credit apart from the personal one: California's $153 and $475 for 2025.
"""

from __future__ import annotations

from datetime import date

from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
from policy_system.decide_eligibility.rules.state_income_tax_ir import (
    build_state_income_tax_rule_ir,
)
from policy_system.stored_records.repository_models import ParameterRecord, ResolvedParameters
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

SEED = SeedSqlMemoryRepository()
ON = date(2025, 6, 1)


class _Schedule:
    """The seed repository, with one jurisdiction's income tax figures replaced."""

    def __init__(self, jurisdiction: str, figures: dict[tuple[str, str], int]) -> None:
        template = next(
            row for row, _, _, _, end in SEED.parameters if end is None and row.jurisdiction_code == jurisdiction
        )
        self.jurisdiction = jurisdiction
        self.rows = {
            key: template.model_copy(update={"param_key": key[0], "dimension": key[1], "value_int": value})
            for key, value in figures.items()
        }

    def jurisdiction_chain(self, jurisdiction: str) -> list[str]:
        return SEED.jurisdiction_chain(jurisdiction)

    def resolve_parameters(self, jurisdiction, as_of, keys_and_dimensions, as_of_recorded=None):  # type: ignore[no-untyped-def]
        if jurisdiction != self.jurisdiction:
            return SEED.resolve_parameters(jurisdiction, as_of, keys_and_dimensions, as_of_recorded)
        found: dict[tuple[str, str], ParameterRecord] = {
            key: self.rows[key] for key in keys_and_dimensions if key in self.rows
        }
        return ResolvedParameters(found, jurisdiction=jurisdiction, as_of=as_of)


def _tax(repo: _Schedule, agi_cents: int, status: str = "single", dependents: int = 0) -> int:
    spec, values = build_state_income_tax_rule_ir(  # type: ignore[arg-type]
        repo, repo.jurisdiction, ON, status, num_dependents=dependents  # type: ignore[arg-type]
    )
    return evaluate_concrete(spec, values, {"annual_agi_cents": agi_cents}).annual_benefit_cents


OHIO_2025 = {
    ("state_pit_active_flag", "default"): 1,
    ("state_pit_bracket_count", "default"): 3,
    ("state_pit_bracket_rate_ppm", "b1"): 0,
    ("state_pit_bracket_rate_ppm", "b2"): 27_500,
    ("state_pit_bracket_rate_ppm", "b3"): 31_250,
    ("state_pit_bracket_upper_cents", "single:b1"): 2_605_000,
    ("state_pit_bracket_upper_cents", "single:b2"): 10_000_000,
    ("state_pit_bracket_base_cents", "b2"): 34_200,
    ("state_pit_bracket_base_cents", "b3"): 239_432,
}


def test_ohio_2025_uses_the_printed_amount_at_each_bracket() -> None:
    ohio = _Schedule("oh", OHIO_2025)
    assert _tax(ohio, 2_000_000) == 0
    # $342.00 plus 2.75% of $23,950.
    assert _tax(ohio, 5_000_000) == 34_200 + 65_862
    # $2,394.32 plus 3.125% of $50,000.
    assert _tax(ohio, 15_000_000) == 239_432 + 156_250


def test_new_jersey_rates_and_bracket_counts_follow_the_filing_status() -> None:
    figures = {
        ("state_pit_active_flag", "default"): 1,
        ("state_pit_bracket_count", "single"): 2,
        ("state_pit_bracket_count", "mfj"): 3,
        ("state_pit_bracket_rate_ppm", "single:b1"): 14_000,
        ("state_pit_bracket_rate_ppm", "single:b2"): 55_250,
        ("state_pit_bracket_rate_ppm", "mfj:b1"): 14_000,
        ("state_pit_bracket_rate_ppm", "mfj:b2"): 17_500,
        ("state_pit_bracket_rate_ppm", "mfj:b3"): 24_500,
        ("state_pit_bracket_upper_cents", "single:b1"): 2_000_000,
        ("state_pit_bracket_upper_cents", "mfj:b1"): 2_000_000,
        ("state_pit_bracket_upper_cents", "mfj:b2"): 5_000_000,
    }
    new_jersey = _Schedule("nj", figures)
    # Single: 1.4% of $20,000 plus 5.525% of $10,000.
    assert _tax(new_jersey, 3_000_000) == 28_000 + 55_250
    # Joint: 1.4% of $20,000, 1.75% of $30,000 and 2.45% of $10,000.
    assert _tax(new_jersey, 6_000_000, "married_filing_jointly") == 28_000 + 52_500 + 24_500


def test_a_dependent_credit_apart_from_the_personal_credit() -> None:
    figures = {
        ("state_pit_active_flag", "default"): 1,
        ("state_pit_bracket_count", "default"): 1,
        ("state_pit_bracket_rate_ppm", "b1"): 10_000,
        ("state_pit_exemption_credit_cents", "default"): 15_300,
        ("state_pit_dependent_credit_cents", "default"): 47_500,
    }
    california = _Schedule("ca", figures)
    # 1% of $200,000 less $153 for the filer and $475 for each of two dependents.
    assert _tax(california, 20_000_000, dependents=2) == 200_000 - 15_300 - 2 * 47_500


def test_a_rate_held_in_basis_points_still_counts() -> None:
    figures = {
        ("state_pit_active_flag", "default"): 1,
        ("state_pit_bracket_count", "default"): 1,
        ("state_pit_bracket_rate_bps", "b1"): 307,
    }
    assert _tax(_Schedule("pa", figures), 1_000_000) == 30_700


def test_a_schedule_with_no_stated_count_has_as_many_brackets_as_rates() -> None:
    figures = {key: value for key, value in OHIO_2025.items() if key[0] != "state_pit_bracket_count"}
    assert _tax(_Schedule("oh", figures), 15_000_000) == 239_432 + 156_250


def test_a_rate_quote_may_print_three_decimals() -> None:
    from policy_system.stored_records.repository_models import (
        candidate_quote_literals,
        quote_contains_literal,
    )

    quote = "$ 342.00 plus 2.750% of the amount in excess of $ 26,050"
    assert any(quote_contains_literal(quote, lit) for lit in candidate_quote_literals(27_500, "ppm"))


def test_rate_quotes_as_rate_tables_print_them() -> None:
    from policy_system.stored_records.repository_models import (
        candidate_quote_literals,
        quote_contains_literal,
    )

    for quote, ppm in (
        ("$ 17,000 $ 720 + 5.75 % $ 17,000", 57_500),
        ("Pay $0.00 plus .25% over $0.00.", 2_500),
        ("$ 0 $ 20,000 .014", 14_000),
        ("$ 40,000 $ 75,000 .05525", 55_250),
    ):
        assert any(quote_contains_literal(quote, lit) for lit in candidate_quote_literals(ppm, "ppm")), quote
