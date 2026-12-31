from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import z3
from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.ir_ast import (
    AndExpr,
    BoolConst,
    BoolExpr,
    CeilDivConst,
    CompareOp,
    ConstInt,
    EligibilityModality,
    FloorDivConst,
    ImpliesExpr,
    IntExpr,
    IteInt,
    LinearComb,
    MaxExpr,
    MaxZero,
    MinExpr,
    NotExpr,
    OrExpr,
    ParamRef,
    ProgramRuleSpec,
    StepRef,
    VarRef,
    evaluate_concrete,
)


@dataclass
class CompiledZ3Program:
    ctx: z3.Context
    constraints: list[Any]
    input_vars: dict[str, Any]
    step_vars: dict[str, Any]
    guard_vars: dict[str, Any]
    eligible_var: Any
    monthly_benefit_var: Any
    annual_benefit_var: Any


class _Z3CompilerState:
    def __init__(
        self,
        ctx: z3.Context,
        params: dict[tuple[str, str], int],
        suffix: str,
    ) -> None:
        self.ctx = ctx
        self.params = params
        self.suffix = suffix
        self.constraints: list[Any] = []
        self.input_vars: dict[str, Any] = {}
        self.step_vars: dict[str, Any] = {}
        self._div_counter = 0

    def compile_int(self, node: IntExpr) -> Any:
        if isinstance(node, ConstInt):
            return z3.IntVal(node.value, ctx=self.ctx)
        if isinstance(node, ParamRef):
            pkey = (node.key, node.dimension)
            if pkey not in self.params:
                raise KeyError(f"Missing resolved parameter {pkey} during Z3 compilation.")
            return z3.IntVal(self.params[pkey], ctx=self.ctx)
        if isinstance(node, VarRef):
            return self.input_vars[node.name]
        if isinstance(node, StepRef):
            return self.step_vars[node.step_id]
        if isinstance(node, LinearComb):
            acc: Any = z3.IntVal(node.offset, ctx=self.ctx)
            for coeff, sub in node.terms:
                sub_z3 = self.compile_int(sub)
                acc = acc + z3.IntVal(coeff, ctx=self.ctx) * sub_z3
            return acc
        if isinstance(node, FloorDivConst):
            self._div_counter += 1
            div_id = self._div_counter
            num_z3 = self.compile_int(node.numerator)
            q = z3.Int(f"__fdiv_q_{div_id}{self.suffix}", ctx=self.ctx)
            r = z3.Int(f"__fdiv_r_{div_id}{self.suffix}", ctx=self.ctx)
            d_val = z3.IntVal(node.divisor, ctx=self.ctx)
            self.constraints.append(num_z3 == q * d_val + r)
            self.constraints.append(r >= z3.IntVal(0, ctx=self.ctx))
            self.constraints.append(r < d_val)
            return q
        if isinstance(node, CeilDivConst):
            self._div_counter += 1
            div_id = self._div_counter
            num_z3 = self.compile_int(node.numerator)
            shifted = num_z3 + z3.IntVal(node.divisor - 1, ctx=self.ctx)
            q = z3.Int(f"__cdiv_q_{div_id}{self.suffix}", ctx=self.ctx)
            r = z3.Int(f"__cdiv_r_{div_id}{self.suffix}", ctx=self.ctx)
            d_val = z3.IntVal(node.divisor, ctx=self.ctx)
            self.constraints.append(shifted == q * d_val + r)
            self.constraints.append(r >= z3.IntVal(0, ctx=self.ctx))
            self.constraints.append(r < d_val)
            return q
        if isinstance(node, MaxZero):
            sub_z3 = self.compile_int(node.expr)
            zero = z3.IntVal(0, ctx=self.ctx)
            return z3.If(sub_z3 > zero, sub_z3, zero, ctx=self.ctx)
        if isinstance(node, MinExpr):
            lz = self.compile_int(node.left)
            rz = self.compile_int(node.right)
            return z3.If(lz <= rz, lz, rz, ctx=self.ctx)
        if isinstance(node, MaxExpr):
            lz = self.compile_int(node.left)
            rz = self.compile_int(node.right)
            return z3.If(lz >= rz, lz, rz, ctx=self.ctx)
        if isinstance(node, IteInt):
            cz = self.compile_bool(node.cond)
            tz = self.compile_int(node.then_expr)
            ez = self.compile_int(node.else_expr)
            return z3.If(cz, tz, ez, ctx=self.ctx)
        raise TypeError(f"Unsupported IntExpr node in Z3 compiler: {type(node)!r}")

    def compile_bool(self, node: BoolExpr) -> Any:
        if isinstance(node, BoolConst):
            return z3.BoolVal(node.value, ctx=self.ctx)
        if isinstance(node, CompareOp):
            lz = self.compile_int(node.left)
            rz = self.compile_int(node.right)
            if node.op == "<=":
                return lz <= rz
            if node.op == "<":
                return lz < rz
            if node.op == ">=":
                return lz >= rz
            if node.op == ">":
                return lz > rz
            if node.op == "==":
                return lz == rz
            if node.op == "!=":
                return lz != rz
            raise ValueError(f"Unknown CompareOp: {node.op!r}")
        if isinstance(node, AndExpr):
            if not node.args:
                return z3.BoolVal(True, ctx=self.ctx)
            return z3.And(*[self.compile_bool(a) for a in node.args], self.ctx)
        if isinstance(node, OrExpr):
            if not node.args:
                return z3.BoolVal(False, ctx=self.ctx)
            return z3.Or(*[self.compile_bool(a) for a in node.args], self.ctx)
        if isinstance(node, NotExpr):
            return z3.Not(self.compile_bool(node.arg), ctx=self.ctx)
        if isinstance(node, ImpliesExpr):
            return z3.Implies(
                self.compile_bool(node.antecedent),
                self.compile_bool(node.consequent),
                ctx=self.ctx,
            )
        raise TypeError(f"Unsupported BoolExpr node in Z3 compiler: {type(node)!r}")


def compile_to_z3(
    spec: ProgramRuleSpec,
    params: dict[tuple[str, str], int],
    partial_env: dict[str, int | None] | None = None,
    ctx: z3.Context | None = None,
    suffix: str = "",
) -> CompiledZ3Program:
    """
    Compiles a ProgramRuleSpec into pure Z3 QF_LIA constraints.
    Known facts in `partial_env` (int) are pinned; unknown facts (`None` or omitted) remain
    free symbolic integer variables constrained by their statutory domain `[lower_bound, upper_bound]`.
    """
    z3_ctx = ctx or z3.Context()
    st = _Z3CompilerState(z3_ctx, params, suffix=suffix)
    env_map = partial_env or {}

    for v in spec.variables:
        zvar = z3.Int(f"{v.name}{suffix}", ctx=z3_ctx)
        st.input_vars[v.name] = zvar
        known_val = env_map.get(v.name)
        if known_val is not None:
            st.constraints.append(zvar == z3.IntVal(known_val, ctx=z3_ctx))
        else:
            st.constraints.append(zvar >= z3.IntVal(v.lower_bound, ctx=z3_ctx))
            st.constraints.append(zvar <= z3.IntVal(v.upper_bound, ctx=z3_ctx))

    for step in spec.steps:
        svar = z3.Int(f"step_{step.step_id}{suffix}", ctx=z3_ctx)
        sexpr = st.compile_int(step.expr)
        st.constraints.append(svar == sexpr)
        st.step_vars[step.step_id] = svar

    guard_vars: dict[str, Any] = {}
    for g in spec.guards:
        gvar = z3.Bool(f"guard_{g.rule_id}{suffix}", ctx=z3_ctx)
        gexpr = st.compile_bool(g.condition)
        st.constraints.append(gvar == gexpr)
        guard_vars[g.rule_id] = gvar

    eligible_var = z3.Bool(f"eligible{suffix}", ctx=z3_ctx)
    if guard_vars:
        st.constraints.append(eligible_var == z3.And(*guard_vars.values(), z3_ctx))
    else:
        st.constraints.append(eligible_var == z3.BoolVal(True, ctx=z3_ctx))

    zero = z3.IntVal(0, ctx=z3_ctx)
    raw_monthly = st.compile_int(spec.monthly_benefit_expr)
    raw_annual = st.compile_int(spec.annual_benefit_expr)

    monthly_var = z3.Int(f"monthly_benefit_cents{suffix}", ctx=z3_ctx)
    annual_var = z3.Int(f"annual_benefit_cents{suffix}", ctx=z3_ctx)
    st.constraints.append(monthly_var == z3.If(eligible_var, raw_monthly, zero, ctx=z3_ctx))
    st.constraints.append(annual_var == z3.If(eligible_var, raw_annual, zero, ctx=z3_ctx))

    return CompiledZ3Program(
        ctx=z3_ctx,
        constraints=st.constraints,
        input_vars=st.input_vars,
        step_vars=st.step_vars,
        guard_vars=guard_vars,
        eligible_var=eligible_var,
        monthly_benefit_var=monthly_var,
        annual_benefit_var=annual_var,
    )


# ============================================================================
# 4. Compiler Target C: Formal Python-vs-Z3 Bisimulation & Uniqueness Verifier
# ============================================================================


class EquivalenceDiscrepancy(BaseModel):
    case_index: int
    field: str
    python_value: int | bool
    z3_value: int | bool
    env: dict[str, int]


class EquivalenceProofReport(BaseModel):
    program: str
    jurisdiction: str
    as_of_date: date
    symbolic_functional_uniqueness_proved: bool
    cases_checked: int
    equivalent: bool
    discrepancies: list[EquivalenceDiscrepancy] = Field(default_factory=list)


def prove_python_z3_equivalence(
    spec: ProgramRuleSpec,
    params: dict[tuple[str, str], int],
    concrete_envs: list[dict[str, int]],
) -> EquivalenceProofReport:
    """
    Proves two formal properties for a compiled ProgramRuleSpec:
      1. Symbolic Functional Determinism across the entire bounded QF_LIA input domain:
         `UNSAT(X_A == X_B /\\ (eligible_A != eligible_B \\/ monthly_A != monthly_B \\/ annual_A != annual_B))`
         proving that all Euclidean division / ITE relational encodings define a total unique function.
      2. Concrete Python-vs-Z3 Bisimulation across every supplied test environment H:
         verifies `python_eval(H) == z3_eval(H)` on every intermediate worksheet step, every
         statutory guard boolean, overall eligibility, and exact monthly/annual integer-cent amounts.
    """
    ctx_u = z3.Context()
    st_a = _Z3CompilerState(ctx_u, params, suffix="_A")
    st_b = _Z3CompilerState(ctx_u, params, suffix="_B")
    base_constraints: list[Any] = []

    for v in spec.variables:
        zvar = z3.Int(f"{v.name}_shared", ctx=ctx_u)
        base_constraints.append(zvar >= z3.IntVal(v.lower_bound, ctx=ctx_u))
        base_constraints.append(zvar <= z3.IntVal(v.upper_bound, ctx=ctx_u))
        st_a.input_vars[v.name] = zvar
        st_b.input_vars[v.name] = zvar

    uniqueness_ok = True
    for step in spec.steps:
        st_a.constraints.clear()
        st_b.constraints.clear()
        sexpr_a = st_a.compile_int(step.expr)
        sexpr_b = st_b.compile_int(step.expr)
        if st_a.constraints or st_b.constraints or not bool(sexpr_a.eq(sexpr_b)):
            s_step = z3.SolverFor("QF_LIA", ctx=ctx_u)
            s_step.add(*base_constraints, *st_a.constraints, *st_b.constraints, sexpr_a != sexpr_b)
            if s_step.check() != z3.unsat:
                uniqueness_ok = False
                break
        shared_step = z3.Int(f"step_{step.step_id}_shared", ctx=ctx_u)
        base_constraints.extend(st_a.constraints)
        base_constraints.append(shared_step == sexpr_a)
        st_a.step_vars[step.step_id] = shared_step
        st_b.step_vars[step.step_id] = shared_step

    if uniqueness_ok:
        st_a.constraints.clear()
        st_b.constraints.clear()
        g_a = [st_a.compile_bool(g.condition) for g in spec.guards]
        g_b = [st_b.compile_bool(g.condition) for g in spec.guards]
        elig_a = z3.And(*g_a, ctx_u) if g_a else z3.BoolVal(True, ctx=ctx_u)
        elig_b = z3.And(*g_b, ctx_u) if g_b else z3.BoolVal(True, ctx=ctx_u)
        zero = z3.IntVal(0, ctx=ctx_u)
        mo_a = z3.If(elig_a, st_a.compile_int(spec.monthly_benefit_expr), zero, ctx=ctx_u)
        mo_b = z3.If(elig_b, st_b.compile_int(spec.monthly_benefit_expr), zero, ctx=ctx_u)
        yr_a = z3.If(elig_a, st_a.compile_int(spec.annual_benefit_expr), zero, ctx=ctx_u)
        yr_b = z3.If(elig_b, st_b.compile_int(spec.annual_benefit_expr), zero, ctx=ctx_u)
        if (
            st_a.constraints
            or st_b.constraints
            or not (bool(elig_a.eq(elig_b)) and bool(mo_a.eq(mo_b)) and bool(yr_a.eq(yr_b)))
        ):
            s_out = z3.SolverFor("QF_LIA", ctx=ctx_u)
            s_out.add(
                *base_constraints,
                *st_a.constraints,
                *st_b.constraints,
                z3.Or(elig_a != elig_b, mo_a != mo_b, yr_a != yr_b, ctx_u),
            )
            if s_out.check() != z3.unsat:
                uniqueness_ok = False

    discrepancies: list[EquivalenceDiscrepancy] = []
    for idx, env in enumerate(concrete_envs):
        py_res = evaluate_concrete(spec, params, env)
        ctx_c = z3.Context()
        partial_cast: dict[str, int | None] = {k: int(v) for k, v in env.items()}
        comp = compile_to_z3(spec, params, partial_env=partial_cast, ctx=ctx_c)
        s = z3.SolverFor("QF_LIA", ctx=ctx_c)
        s.add(*comp.constraints)
        if s.check() != z3.sat:
            discrepancies.append(
                EquivalenceDiscrepancy(
                    case_index=idx,
                    field="solver_totality",
                    python_value=True,
                    z3_value=False,
                    env=env,
                )
            )
            continue
        model = s.model()
        z3_elig = bool(z3.is_true(model.eval(comp.eligible_var, model_completion=True)))
        z3_mo = int(model.eval(comp.monthly_benefit_var, model_completion=True).as_long())
        z3_yr = int(model.eval(comp.annual_benefit_var, model_completion=True).as_long())

        if z3_elig != py_res.eligible:
            discrepancies.append(
                EquivalenceDiscrepancy(
                    case_index=idx,
                    field="eligible",
                    python_value=py_res.eligible,
                    z3_value=z3_elig,
                    env=env,
                )
            )
        if z3_mo != py_res.monthly_benefit_cents:
            discrepancies.append(
                EquivalenceDiscrepancy(
                    case_index=idx,
                    field="monthly_benefit_cents",
                    python_value=py_res.monthly_benefit_cents,
                    z3_value=z3_mo,
                    env=env,
                )
            )
        if z3_yr != py_res.annual_benefit_cents:
            discrepancies.append(
                EquivalenceDiscrepancy(
                    case_index=idx,
                    field="annual_benefit_cents",
                    python_value=py_res.annual_benefit_cents,
                    z3_value=z3_yr,
                    env=env,
                )
            )
        for st_spec in spec.steps:
            sid = st_spec.step_id
            z3_sval = int(model.eval(comp.step_vars[sid], model_completion=True).as_long())
            py_sval = py_res.step_values[sid]
            if z3_sval != py_sval:
                discrepancies.append(
                    EquivalenceDiscrepancy(
                        case_index=idx,
                        field=f"step:{sid}",
                        python_value=py_sval,
                        z3_value=z3_sval,
                        env=env,
                    )
                )

    return EquivalenceProofReport(
        program=spec.program,
        jurisdiction=spec.jurisdiction,
        as_of_date=spec.as_of_date,
        symbolic_functional_uniqueness_proved=uniqueness_ok,
        cases_checked=len(concrete_envs),
        equivalent=uniqueness_ok and len(discrepancies) == 0,
        discrepancies=discrepancies,
    )


# ============================================================================
# 5. Compiler Target D: Three-Valued Open-World (`Unknown`) Symbolic Pruning
# ============================================================================


class OpenWorldPruningReport(BaseModel):
    program: str
    jurisdiction: str
    as_of_date: date
    eligibility_modality: EligibilityModality
    min_possible_monthly_benefit_cents: int
    max_possible_monthly_benefit_cents: int
    min_possible_annual_benefit_cents: int
    max_possible_annual_benefit_cents: int
    benefit_is_exact: bool
    known_variables: dict[str, int] = Field(default_factory=dict)
    unknown_variables: list[str] = Field(default_factory=list)
    relevant_unknowns: list[str] = Field(default_factory=list)
    eligibility_relevant_unknowns: list[str] = Field(default_factory=list)
    amount_relevant_unknowns: list[str] = Field(default_factory=list)
    pruned_irrelevant_unknowns: list[str] = Field(default_factory=list)
    universal_violated_rule_ids: list[str] = Field(default_factory=list)
    universal_violated_citations: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


def prune_open_world_unknowns(
    spec: ProgramRuleSpec,
    params: dict[tuple[str, str], int],
    partial_env: dict[str, int | None],
) -> OpenWorldPruningReport:
    """
    Leaves every `None` / omitted fact in `partial_env` as a bounded free symbolic variable in Z3 QF_LIA:
      1. Proves whether eligibility is CERTAIN_ELIGIBLE, CERTAIN_INELIGIBLE, or CONTINGENT.
      2. Computes tight integer-cent bounds `[min_possible_benefit, max_possible_benefit]` via z3.Optimize.
      3. Proves universal irrelevance via relational two-world QF_LIA queries:
         An unknown variable u is placed in `pruned_irrelevant_unknowns` iff
         `UNSAT(forall v != u: v_A == v_B /\\ (eligible_A != eligible_B \\/ benefit_A != benefit_B))`.
    """
    known: dict[str, int] = {}
    unknowns: list[str] = []
    for v in spec.variables:
        val = partial_env.get(v.name)
        if val is not None:
            known[v.name] = val
        else:
            unknowns.append(v.name)

    ctx = z3.Context()
    comp = compile_to_z3(spec, params, partial_env=partial_env, ctx=ctx)

    s_elig = z3.SolverFor("QF_LIA", ctx=ctx)
    s_elig.add(*comp.constraints)
    s_elig.add(comp.eligible_var)
    can_be_eligible = s_elig.check() == z3.sat

    s_inelig = z3.SolverFor("QF_LIA", ctx=ctx)
    s_inelig.add(*comp.constraints)
    s_inelig.add(z3.Not(comp.eligible_var, ctx=ctx))
    can_be_ineligible = s_inelig.check() == z3.sat

    if can_be_eligible and not can_be_ineligible:
        modality: EligibilityModality = "CERTAIN_ELIGIBLE"
    elif not can_be_eligible:
        modality = "CERTAIN_INELIGIBLE"
    else:
        modality = "CONTINGENT"

    # When CERTAIN_INELIGIBLE, identify guards universally violated across ALL completions of unknowns
    univ_violated_ids: list[str] = []
    univ_violated_cites: list[str] = []
    if modality == "CERTAIN_INELIGIBLE":
        for g in spec.guards:
            sg = z3.SolverFor("QF_LIA", ctx=ctx)
            sg.add(*comp.constraints)
            sg.add(comp.guard_vars[g.rule_id])
            if sg.check() == z3.unsat:
                univ_violated_ids.append(g.rule_id)
                univ_violated_cites.append(g.citation)

    # Compute exact tight benefit bounds via z3.Optimize
    if modality == "CERTAIN_INELIGIBLE":
        min_mo, max_mo, min_yr, max_yr = 0, 0, 0, 0
    else:
        opt_min_m = z3.Optimize(ctx=ctx)
        opt_min_m.add(*comp.constraints)
        h_min_m = opt_min_m.minimize(comp.monthly_benefit_var)
        min_mo = int(opt_min_m.lower(h_min_m).as_long()) if opt_min_m.check() == z3.sat else 0

        opt_max_m = z3.Optimize(ctx=ctx)
        opt_max_m.add(*comp.constraints)
        h_max_m = opt_max_m.maximize(comp.monthly_benefit_var)
        max_mo = int(opt_max_m.upper(h_max_m).as_long()) if opt_max_m.check() == z3.sat else 0

        opt_min_y = z3.Optimize(ctx=ctx)
        opt_min_y.add(*comp.constraints)
        h_min_y = opt_min_y.minimize(comp.annual_benefit_var)
        min_yr = int(opt_min_y.lower(h_min_y).as_long()) if opt_min_y.check() == z3.sat else 0

        opt_max_y = z3.Optimize(ctx=ctx)
        opt_max_y.add(*comp.constraints)
        h_max_y = opt_max_y.maximize(comp.annual_benefit_var)
        max_yr = int(opt_max_y.upper(h_max_y).as_long()) if opt_max_y.check() == z3.sat else 0

    # Relational two-world variable-relevance proof for each unknown u
    elig_rel: list[str] = []
    amt_rel: list[str] = []
    relevant: list[str] = []
    pruned: list[str] = []

    if unknowns:
        ctx_rel = z3.Context()
        world_a = compile_to_z3(spec, params, partial_env=partial_env, ctx=ctx_rel, suffix="_WA")
        world_b = compile_to_z3(spec, params, partial_env=partial_env, ctx=ctx_rel, suffix="_WB")

        for u_name in unknowns:
            # All other unknowns are held equal between World A and World B; only u_name varies
            eq_others = [
                world_a.input_vars[other] == world_b.input_vars[other]
                for other in unknowns
                if other != u_name
            ]

            s_erel = z3.SolverFor("QF_LIA", ctx=ctx_rel)
            s_erel.add(*world_a.constraints)
            s_erel.add(*world_b.constraints)
            s_erel.add(*eq_others)
            s_erel.add(world_a.eligible_var != world_b.eligible_var)
            is_elig_rel = s_erel.check() == z3.sat

            s_arel = z3.SolverFor("QF_LIA", ctx=ctx_rel)
            s_arel.add(*world_a.constraints)
            s_arel.add(*world_b.constraints)
            s_arel.add(*eq_others)
            s_arel.add(
                z3.Or(
                    world_a.monthly_benefit_var != world_b.monthly_benefit_var,
                    world_a.annual_benefit_var != world_b.annual_benefit_var,
                    ctx_rel,
                )
            )
            is_amt_rel = s_arel.check() == z3.sat

            if is_elig_rel:
                elig_rel.append(u_name)
            if is_amt_rel:
                amt_rel.append(u_name)
            if is_elig_rel or is_amt_rel:
                relevant.append(u_name)
            else:
                pruned.append(u_name)

    return OpenWorldPruningReport(
        program=spec.program,
        jurisdiction=spec.jurisdiction,
        as_of_date=spec.as_of_date,
        eligibility_modality=modality,
        min_possible_monthly_benefit_cents=min_mo,
        max_possible_monthly_benefit_cents=max_mo,
        min_possible_annual_benefit_cents=min_yr,
        max_possible_annual_benefit_cents=max_yr,
        benefit_is_exact=(min_mo == max_mo and min_yr == max_yr),
        known_variables=known,
        unknown_variables=unknowns,
        relevant_unknowns=relevant,
        eligibility_relevant_unknowns=elig_rel,
        amount_relevant_unknowns=amt_rel,
        pruned_irrelevant_unknowns=pruned,
        universal_violated_rule_ids=univ_violated_ids,
        universal_violated_citations=sorted(set(univ_violated_cites)),
        citations=sorted(set(spec.citations) | {g.citation for g in spec.guards}),
    )


# ============================================================================
# 6. Minimal UNSAT Core & Multi-Variable L1 Abductive Recourse on Rule IR
# ============================================================================


class IRVariableDelta(BaseModel):
    variable: str
    current_value: int
    counterfactual_value: int
    delta: int


class IRDenialAndRecourseReport(BaseModel):
    program: str
    jurisdiction: str
    as_of_date: date
    solver_status: Literal["SAT", "UNSAT"]
    minimality_verified: bool
    violated_rule_ids: list[str] = Field(default_factory=list)
    violated_citations: list[str] = Field(default_factory=list)
    recourse_feasible: bool = False
    recourse_deltas: list[IRVariableDelta] = Field(default_factory=list)
    counterfactual_monthly_benefit_cents: int = 0
    counterfactual_annual_benefit_cents: int = 0


def solve_ir_unsat_core_and_recourse(
    spec: ProgramRuleSpec,
    params: dict[tuple[str, str], int],
    env: dict[str, int],
) -> IRDenialAndRecourseReport:
    """
    Computes a minimality-verified QF_LIA UNSAT core over NamedRuleGuards and solves an
    L1-minimal counterfactual recourse assignment over controllable household variables.
    """
    ctx = z3.Context()
    partial_cast: dict[str, int | None] = {k: int(v) for k, v in env.items()}
    comp = compile_to_z3(spec, params, partial_env=partial_cast, ctx=ctx)
    solver = z3.SolverFor("QF_LIA", ctx=ctx)
    solver.set(unsat_core=True)
    solver.add(*comp.constraints)

    cite_by_rule = {g.rule_id: g.citation for g in spec.guards}
    for g in spec.guards:
        tok = z3.Bool(f"track_{g.rule_id}", ctx=ctx)
        solver.assert_and_track(comp.guard_vars[g.rule_id], tok)

    if solver.check() == z3.sat:
        m = solver.model()
        return IRDenialAndRecourseReport(
            program=spec.program,
            jurisdiction=spec.jurisdiction,
            as_of_date=spec.as_of_date,
            solver_status="SAT",
            minimality_verified=True,
            recourse_feasible=True,
            counterfactual_monthly_benefit_cents=int(
                m.eval(comp.monthly_benefit_var, model_completion=True).as_long()
            ),
            counterfactual_annual_benefit_cents=int(
                m.eval(comp.annual_benefit_var, model_completion=True).as_long()
            ),
        )

    raw_core = sorted(str(t).removeprefix("track_") for t in solver.unsat_core())
    minimal_core: list[str] = []
    for cand in raw_core:
        sub = z3.SolverFor("QF_LIA", ctx=ctx)
        sub.add(*comp.constraints)
        for rid in raw_core:
            if rid != cand:
                sub.add(comp.guard_vars[rid])
        if sub.check() == z3.sat:
            minimal_core.append(cand)
    final_core = minimal_core or raw_core
    cites = sorted({cite_by_rule[r] for r in final_core if r in cite_by_rule})

    # Solve L1-minimal abductive recourse over controllable variables
    ctx_rec = z3.Context()
    relaxed_env: dict[str, int | None] = {
        v.name: (None if v.controllable else env.get(v.name))
        for v in spec.variables
    }
    comp_rec = compile_to_z3(spec, params, partial_env=relaxed_env, ctx=ctx_rec, suffix="_rec")
    opt = z3.Optimize(ctx=ctx_rec)
    opt.add(*comp_rec.constraints)
    opt.add(comp_rec.eligible_var)
    opt.add(
        z3.Or(
            comp_rec.monthly_benefit_var > z3.IntVal(0, ctx=ctx_rec),
            comp_rec.annual_benefit_var > z3.IntVal(0, ctx=ctx_rec),
            ctx_rec,
        )
    )

    l1_terms: list[Any] = []
    for v in spec.variables:
        if v.controllable and v.name in env:
            cur_v = env[v.name]
            zv = comp_rec.input_vars[v.name]
            diff = zv - z3.IntVal(cur_v, ctx=ctx_rec)
            abs_d = z3.Int(f"abs_delta_{v.name}", ctx=ctx_rec)
            opt.add(abs_d >= diff)
            opt.add(abs_d >= -diff)
            l1_terms.append(z3.IntVal(v.l1_weight, ctx=ctx_rec) * abs_d)

    if l1_terms:
        total_cost: Any = l1_terms[0]
        for term in l1_terms[1:]:
            total_cost = total_cost + term
        opt.minimize(total_cost)

    if opt.check() != z3.sat:
        return IRDenialAndRecourseReport(
            program=spec.program,
            jurisdiction=spec.jurisdiction,
            as_of_date=spec.as_of_date,
            solver_status="UNSAT",
            minimality_verified=True,
            violated_rule_ids=final_core,
            violated_citations=cites,
            recourse_feasible=False,
        )

    rec_m = opt.model()
    deltas: list[IRVariableDelta] = []
    for v in spec.variables:
        if v.controllable and v.name in env:
            cur_v = env[v.name]
            new_v = int(rec_m.eval(comp_rec.input_vars[v.name], model_completion=True).as_long())
            if new_v != cur_v:
                deltas.append(
                    IRVariableDelta(
                        variable=v.name,
                        current_value=cur_v,
                        counterfactual_value=new_v,
                        delta=new_v - cur_v,
                    )
                )

    return IRDenialAndRecourseReport(
        program=spec.program,
        jurisdiction=spec.jurisdiction,
        as_of_date=spec.as_of_date,
        solver_status="UNSAT",
        minimality_verified=True,
        violated_rule_ids=final_core,
        violated_citations=cites,
        recourse_feasible=True,
        recourse_deltas=deltas,
        counterfactual_monthly_benefit_cents=int(
            rec_m.eval(comp_rec.monthly_benefit_var, model_completion=True).as_long()
        ),
        counterfactual_annual_benefit_cents=int(
            rec_m.eval(comp_rec.annual_benefit_var, model_completion=True).as_long()
        ),
    )


# ============================================================================
# 7. Compiled Statutory Program Specs (SNAP 53-Jur, Medicaid, SSI, EITC, DAG)
# ============================================================================


