"""Z3 checks used by the existing evaluator, with no approximate fallback."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import z3

from policy_system.read_and_change_rules.rules_corpus.published_rule_contracts import (
    PublishedRuleCheck,
    PublishedRuleFact,
    PublishedRuleParameterTrace,
    PublishedRuleRecord,
    exact_scalar,
)
from policy_system.stored_records.repository_models import PolicyRepositoryProtocol

MAX_EXPRESSION_BYTES = 32_000
MAX_AST_NODES = 10_000
MAX_ASSERTIONS = 128
MAX_NESTING = 128
SOLVER_TIMEOUT_MS = 1_000
SOLVER_RESOURCE_LIMIT = 1_000_000
logger = logging.getLogger(__name__)
CASE_FACT_UNITS = {
    "monthly_rent_or_mortgage_cents": "cents",
    "countable_resources_cents": "cents",
    "federal_income_tax_liability_cents": "cents",
    "property_assessed_value_cents": "cents",
    "phl_wage_tax_withheld_cents": "cents",
    "federal_tax_refund_cents": "cents",
    "years_owned_and_occupied": "years",
    "months_since_tax_refund_receipt": "months",
    "assessment_increase_1yr_bps": "bps",
    "assessment_increase_5yr_bps": "bps",
    "has_heating_cooling_or_liheap_gt_20": "boolean",
    "heating_cooling_only_from_energy_assistance": "boolean",
    "is_homeowner_primary_residence": "boolean",
    "real_estate_taxes_current_or_in_payment_agreement": "boolean",
    "irc_7216_consent_signed": "boolean",
}


class UnsupportedRuleExpression(ValueError):
    """The expression is outside the explicitly supported SMT-LIB fragment."""


def validate_assertion_commands(expression: str) -> None:
    """Screen commands, not expression syntax; Z3 parses and types expressions."""
    if not expression or len(expression.encode("utf-8")) > MAX_EXPRESSION_BYTES:
        raise UnsupportedRuleExpression("Expression size is outside supported limits.")
    depth = 0
    heads = 0
    position = 0
    while position < len(expression):
        char = expression[position]
        if char == ";":
            newline = expression.find("\n", position)
            position = len(expression) if newline < 0 else newline + 1
            continue
        if char.isspace():
            position += 1
            continue
        if char in {'"', "|"}:
            raise UnsupportedRuleExpression("String and quoted-symbol syntax is not supported.")
        if char == "(":
            if depth == 0:
                head_start = position + 1
                while head_start < len(expression) and expression[head_start].isspace():
                    head_start += 1
                head_end = head_start
                while head_end < len(expression) and not (
                    expression[head_end].isspace() or expression[head_end] in "()"
                ):
                    head_end += 1
                if expression[head_start:head_end] != "assert":
                    raise UnsupportedRuleExpression("Only assert commands are accepted.")
                heads += 1
            depth += 1
            if depth > MAX_NESTING or heads > MAX_ASSERTIONS:
                raise UnsupportedRuleExpression("Expression structure exceeds supported limits.")
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise UnsupportedRuleExpression("Expression parentheses are not balanced.")
        elif depth == 0:
            raise UnsupportedRuleExpression("Top-level expression data is not accepted.")
        position += 1
    if depth or not heads:
        raise UnsupportedRuleExpression("No complete assertion was supplied.")


def _symbols_and_assertions(
    rule: PublishedRuleRecord, context: Any,
) -> tuple[dict[str, Any], list[Any]]:
    validate_assertion_commands(rule.executable_expression)
    constructors = {"Bool": z3.Bool, "Int": z3.Int, "Real": z3.Real}
    symbols = {
        binding.symbol: constructors[binding.sort](binding.symbol, ctx=context)
        for binding in rule.bindings
    }
    try:
        assertions = list(z3.parse_smt2_string(
            rule.executable_expression, decls=symbols, ctx=context,
        ))
    except z3.Z3Exception as exc:
        raise UnsupportedRuleExpression(
            "The expression cannot be parsed with its explicit typed symbol declarations."
        ) from exc
    if not assertions:
        raise UnsupportedRuleExpression("At least one Boolean assertion is required.")
    pending = list(assertions)
    visited: set[int] = set()
    used_symbols: set[str] = set()
    while pending:
        node = pending.pop()
        node_id = node.get_id()
        if node_id in visited:
            continue
        visited.add(node_id)
        if len(visited) > MAX_AST_NODES:
            raise UnsupportedRuleExpression("The parsed expression is too large.")
        if z3.is_quantifier(node):
            raise UnsupportedRuleExpression("Quantified expressions are not supported.")
        if node.sort().kind() not in {z3.Z3_BOOL_SORT, z3.Z3_INT_SORT, z3.Z3_REAL_SORT}:
            raise UnsupportedRuleExpression(
                "Only scalar Boolean and arithmetic sorts are supported."
            )
        if z3.is_app(node) and node.decl().kind() == z3.Z3_OP_UNINTERPRETED:
            if node.num_args() or str(node.decl().name()) not in symbols:
                raise UnsupportedRuleExpression("Every scalar requires an explicit binding.")
            used_symbols.add(str(node.decl().name()))
        pending.extend(node.children())
    if used_symbols != set(symbols):
        raise UnsupportedRuleExpression(
            "Every declared binding must occur in the rule expression."
        )
    return symbols, assertions


def validate_rule_expression(rule: PublishedRuleRecord) -> None:
    _symbols_and_assertions(rule, z3.Context())


def rule_set_conflict(rules: list[PublishedRuleRecord]) -> bool:
    """Check joint consistency; never interpret an inconsistent set as ineligibility."""
    if len({rule.program_code for rule in rules}) != 1:
        raise ValueError("Consistency checks require one exact program identity.")
    if len({rule.rule_id for rule in rules}) != len(rules):
        return True
    bindings: dict[str, object] = {}
    context = z3.Context()
    solver = _solver(context)
    for rule in rules:
        for binding in rule.bindings:
            definition = binding.model_dump()
            if binding.symbol in bindings and bindings[binding.symbol] != definition:
                return True
            bindings[binding.symbol] = definition
        _, assertions = _symbols_and_assertions(rule, context)
        solver.add(*assertions)
    outcome = solver.check()
    if outcome == z3.unknown:
        raise RuntimeError("Joint rule consistency was not decided.")
    return bool(outcome == z3.unsat)


@dataclass
class _BoundInputs:
    values: dict[str, object]
    missing_facts: list[str]
    missing_parameters: list[str]
    invalid: bool
    parameters: list[PublishedRuleParameterTrace]


def _bind_inputs(
    rule: PublishedRuleRecord,
    repo: PolicyRepositoryProtocol,
    *,
    jurisdiction: str,
    policy_date: date,
    recorded_at: datetime,
    case_fields: Mapping[str, object],
    program_facts: Mapping[str, PublishedRuleFact],
    member_ids: set[str],
) -> _BoundInputs:
    result = _BoundInputs({}, [], [], False, [])
    specs = [
        (binding.parameter_key, binding.parameter_dimension)
        for binding in rule.bindings
        if binding.source == "parameter"
        and binding.parameter_key is not None
        and binding.parameter_dimension is not None
    ]
    parameters = repo.resolve_parameters(
        jurisdiction, policy_date, specs, as_of_recorded=recorded_at,
    ) if specs else {}
    for binding in rule.bindings:
        value: object = None
        if binding.source == "parameter":
            key = (str(binding.parameter_key), str(binding.parameter_dimension))
            parameter = parameters.get(key)
            if parameter is None:
                result.missing_parameters.append(f"{key[0]} ({key[1]})")
                continue
            if parameter.unit != binding.unit:
                result.invalid = True
                continue
            value = parameter.value_int
            if binding.sort == "Bool" and parameter.unit == "boolean_int" and value in (0, 1):
                value = bool(value)
            result.parameters.append(PublishedRuleParameterTrace(
                symbol=binding.symbol,
                parameter_id=parameter.param_id,
                parameter_key=parameter.param_key,
                dimension=parameter.dimension,
                unit=parameter.unit,
                effective_from=parameter.effective_from,
                effective_to=parameter.effective_to,
                citation=parameter.citation,
                quote_sha256=parameter.quote_sha256,
            ))
        elif binding.source == "case_fact":
            if CASE_FACT_UNITS.get(str(binding.fact_key)) != binding.unit:
                result.invalid = True
                continue
            value = case_fields.get(str(binding.fact_key))
            if value is None:
                result.missing_facts.append(str(binding.fact_key))
                continue
        else:
            fact = program_facts.get(str(binding.fact_key))
            if fact is None:
                result.missing_facts.append(f"{rule.program_code}.{binding.fact_key}")
                continue
            if (
                fact.sort != binding.sort
                or fact.unit != binding.unit
                or fact.household_unit != binding.household_unit
                or fact.period_start != binding.period_start
                or fact.period_end != binding.period_end
                or not set(fact.member_ids) <= member_ids
            ):
                result.invalid = True
                continue
            value = fact.value
        if not exact_scalar(binding.sort, value):
            result.invalid = True
        else:
            result.values[binding.symbol] = value
    return result


def _solver(context: Any) -> Any:
    solver = z3.Solver(ctx=context)
    solver.set(timeout=SOLVER_TIMEOUT_MS, rlimit=SOLVER_RESOURCE_LIMIT)
    return solver


def check_published_rule(
    rule: PublishedRuleRecord,
    repo: PolicyRepositoryProtocol,
    *,
    jurisdiction: str,
    policy_date: date,
    recorded_at: datetime,
    case_fields: Mapping[str, object],
    program_facts: Mapping[str, PublishedRuleFact],
    member_ids: set[str],
) -> PublishedRuleCheck:
    check = PublishedRuleCheck(
        local_revision_id=rule.local_revision_id,
        publication_id=rule.publication_id,
        rule_id=rule.rule_id,
        version=rule.version,
        program_code=rule.program_code,
        calculation_program=rule.calculation_program,
        status="OPERATIONAL_ERROR",
        source_revision=rule.source_revision,
        source_digest=rule.source_digest,
        citations=rule.citations,
        explanation="The published rule check could not be completed.",
    )
    try:
        context = z3.Context()
        symbols, assertions = _symbols_and_assertions(rule, context)
        solver = _solver(context)
        solver.add(*assertions)
        baseline = solver.check()
        if baseline == z3.unsat:
            check.status = "RULE_CONFLICT"
            check.solver_outcome = "UNSAT"
            check.explanation = "The rule is inconsistent before household inputs are applied."
            return check
        if baseline == z3.unknown:
            return _unknown_result(check, solver)
        bound = _bind_inputs(
            rule, repo,
            jurisdiction=jurisdiction, policy_date=policy_date, recorded_at=recorded_at,
            case_fields=case_fields, program_facts=program_facts, member_ids=member_ids,
        )
        check.missing_facts = bound.missing_facts
        check.missing_parameters = bound.missing_parameters
        check.parameters = bound.parameters
        if bound.invalid:
            check.status = "INVALID_BINDING"
            check.explanation = (
                "A fact or parameter has an incompatible type, unit, household, or period."
            )
        elif bound.missing_parameters:
            check.status = "MISSING_PARAMETER"
            check.explanation = (
                "A required governed parameter is unavailable at this policy snapshot."
            )
        elif bound.missing_facts:
            check.status = "MISSING_FACT"
            check.explanation = (
                "Required household facts were not supplied; no zero or false was assumed."
            )
        else:
            for symbol, value in bound.values.items():
                term = symbols[symbol]
                if type(value) is bool:
                    scalar = z3.BoolVal(value, ctx=context)
                elif type(value) is int:
                    scalar = z3.IntVal(value, ctx=context)
                else:
                    scalar = z3.RealVal(str(value), ctx=context)
                solver.add(term == scalar)
            outcome = solver.check()
            if outcome == z3.sat:
                check.status = "SAT"
                check.solver_outcome = "SAT"
                check.explanation = (
                    "The bound inputs satisfy this published rule. This is not proof "
                    "of complete program eligibility and does not calculate a benefit."
                )
            elif outcome == z3.unsat:
                check.status = "UNMET_CONDITION"
                check.solver_outcome = "UNSAT"
                check.explanation = "The supplied inputs do not satisfy this published rule."
            else:
                return _unknown_result(check, solver)
    except UnsupportedRuleExpression:
        check.status = "UNSUPPORTED_EXPRESSION"
        check.explanation = (
            "The rule is outside the supported, explicitly declared SMT-LIB fragment."
        )
    except Exception:
        # Household values and solver diagnostics must never be logged or returned.
        logger.error("published_rule_check_failed")
        check.status = "OPERATIONAL_ERROR"
        check.solver_outcome = "ERROR"
    return check


def _unknown_result(check: PublishedRuleCheck, solver: Any) -> PublishedRuleCheck:
    reason = solver.reason_unknown().lower()
    check.solver_outcome = "UNKNOWN"
    check.status = (
        "TIMEOUT" if "timeout" in reason or "canceled" in reason else "UNKNOWN"
    )
    check.explanation = (
        "The solver reached its time limit; no eligibility conclusion is available."
        if check.status == "TIMEOUT"
        else "The solver could not decide this rule within its resource limits."
    )
    return check
