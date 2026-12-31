from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from policy_system.decide_eligibility.rules.evaluator import MultiProgramEvaluator
from policy_system.decide_eligibility.rules.figure_years import figure_year_note
from policy_system.decide_eligibility.rules.jurisdiction_calendar import today_in
from policy_system.decide_eligibility.verification.prover_cliffs import (
    solve_snap_gross_income_cliff,
)
from policy_system.decide_eligibility.verification.prover_denial import (
    clone_case_with_updates,
    prove_snap_denial_unsat_core,
)
from policy_system.stored_records.repository import (
    PolicyRepositoryProtocol,
)

if TYPE_CHECKING:
    from policy_system.connect_software.http_api import (
        AudienceLens,
    )
else:
    AudienceLens = Literal["public", "caseworker", "vita_preparer", "policy_editor"]


from policy_system.read_and_change_rules.chat_models import (
    RuleMapEdge,
    RuleMapNode,
    RuleMapRequest,
    RuleMapResponse,
    _fmt_cents_two_dec,
)
from policy_system.stored_records.repository_models import verify_parameter_against_quote


class ChatRuleMapMixin:
    _repo: PolicyRepositoryProtocol
    _evaluator: MultiProgramEvaluator

    def build_rule_map(self, req: RuleMapRequest) -> RuleMapResponse:
        evaluator = MultiProgramEvaluator(self._repo)
        case_curr = clone_case_with_updates(
            req.case, jurisdiction=req.jurisdiction, as_of_date=req.as_of_date
        )
        ev_curr = evaluator.evaluate_all(req.members, case_curr)
        ev_comp = None
        if req.compare_as_of_date is not None:
            case_comp = clone_case_with_updates(
                req.case, jurisdiction=req.jurisdiction, as_of_date=req.compare_as_of_date
            )
            ev_comp = evaluator.evaluate_all(req.members, case_comp)

        chapters_curr = self._repo.list_chapters(
            as_of=req.as_of_date, jurisdiction=req.jurisdiction
        )
        chapters_latest = self._repo.list_chapters(
            as_of=today_in(req.jurisdiction), jurisdiction=req.jurisdiction
        )
        latest_eff = max(
            (c.effective_from for c in chapters_latest if c.program == req.program),
            default=None,
        )
        curr_eff = max(
            (c.effective_from for c in chapters_curr if c.program == req.program),
            default=None,
        )
        is_past = bool(latest_eff and curr_eff and curr_eff < latest_eff)

        det_curr = next(
            (r for r in ev_curr.results if r.program == req.program), ev_curr.results[0]
        )
        det_comp = (
            next((r for r in ev_comp.results if r.program == req.program), None)
            if ev_comp is not None
            else None
        )

        prog_chapters = [c for c in chapters_curr if c.program == req.program] or chapters_curr[:1]
        gov_ch = prog_chapters[0] if prog_chapters else None
        default_cite = gov_ch.citation if gov_ch else det_curr.program
        default_url = gov_ch.source_url if gov_ch else ""
        default_dates = (
            f"{gov_ch.effective_from.isoformat()} to "
            f"{gov_ch.effective_to.isoformat() if gov_ch.effective_to else 'Open'}"
            if gov_ch
            else req.as_of_date.isoformat()
        )

        ws_curr = {w.step: w for w in det_curr.worksheet}
        ws_comp = {w.step: w for w in det_comp.worksheet} if det_comp else {}

        nodes: list[RuleMapNode] = []
        edges: list[RuleMapEdge] = []

        if req.program == "SNAP" and ws_curr:
            hh_size = len(ev_curr.units.snap_member_ids)
            comp_hh = len(ev_comp.units.snap_member_ids) if ev_comp else hh_size

            def _ws_val(ws_map: dict[str, Any], key: str) -> str:
                if key not in ws_map:
                    return "N/A"
                return _fmt_cents_two_dec(ws_map[key].amount_cents)

            snap_blueprint = [
                (
                    "hh_size",
                    "Unit | People",
                    "SNAP Household Size",
                    str(hh_size),
                    str(comp_hh) if ev_comp else None,
                    "Count of members under 7 CFR sec. 273.1",
                    "Roster facts (purchase & prepare + mandatory family)",
                    0,
                    0,
                ),
                (
                    "gross_income",
                    "Step 1 | Gross",
                    "Countable Gross Income",
                    _ws_val(ws_curr, "gross_income"),
                    _ws_val(ws_comp, "gross_income") if ev_comp else None,
                    "Wages + unearned monthly income",
                    "PersonFact wages & unearned income",
                    0,
                    1,
                ),
                (
                    "gross_limit",
                    "Step 2 | Ceiling",
                    "Jurisdiction Gross Limit",
                    _ws_val(ws_curr, "gross_limit"),
                    _ws_val(ws_comp, "gross_limit") if ev_comp else None,
                    "FPL monthly base x snap_gross_limit_bps",
                    "hh_size + jurisdiction BBCE/federal bps",
                    1,
                    0,
                ),
                (
                    "earned_income_deduction",
                    "Step 3 | 20% Ded",
                    "Earned Income Deduction",
                    _ws_val(ws_curr, "earned_income_deduction"),
                    _ws_val(ws_comp, "earned_income_deduction") if ev_comp else None,
                    "20% of countable monthly earned wages",
                    "gross wages + earned_income_deduction_bps",
                    1,
                    1,
                ),
                (
                    "standard_deduction",
                    "Step 4 | Std Ded",
                    "Standard Deduction",
                    _ws_val(ws_curr, "standard_deduction"),
                    _ws_val(ws_comp, "standard_deduction") if ev_comp else None,
                    "Household-size standard deduction table",
                    "hh_size + standard_deduction_cents",
                    1,
                    2,
                ),
                (
                    "excess_shelter_deduction",
                    "Step 5 | Shelter",
                    "Excess Shelter Deduction",
                    _ws_val(ws_curr, "excess_shelter_deduction"),
                    _ws_val(ws_comp, "excess_shelter_deduction") if ev_comp else None,
                    (
                        "Shelter + HCSUA above 50% post-deduction income "
                        "(capped unless elderly/disabled)"
                    ),
                    "rent + hcsua_cents + excess_shelter_cap_cents",
                    2,
                    1,
                ),
                (
                    "net_income",
                    "Step 6 | Net",
                    "Countable Net Income",
                    _ws_val(ws_curr, "net_income"),
                    _ws_val(ws_comp, "net_income") if ev_comp else None,
                    "max(0, gross - earned_ded - std_ded - excess_shelter)",
                    "gross_income, deductions",
                    3,
                    1,
                ),
                (
                    "net_limit",
                    "Step 7 | 100% FPL",
                    "Net Income Limit",
                    _ws_val(ws_curr, "net_limit"),
                    _ws_val(ws_comp, "net_limit") if ev_comp else None,
                    "100% Federal Poverty Level for SNAP unit size",
                    "hh_size + fpl_100_monthly_cents",
                    3,
                    2,
                ),
                (
                    "expected_contribution",
                    "Step 8 | 30% Net",
                    "30% Household Contribution",
                    _ws_val(ws_curr, "expected_contribution"),
                    _ws_val(ws_comp, "expected_contribution") if ev_comp else None,
                    "ceil_dollar(30% x countable_net_income)",
                    "net_income + 7 CFR sec. 273.10(e)(2)(ii)(A)(1)",
                    4,
                    0,
                ),
                (
                    "max_allotment",
                    "Step 9 | Max",
                    "Maximum SNAP Allotment",
                    _ws_val(ws_curr, "max_allotment"),
                    _ws_val(ws_comp, "max_allotment") if ev_comp else None,
                    "Maximum monthly allotment for household size",
                    "hh_size + max_allotment_cents",
                    4,
                    2,
                ),
                (
                    "final_allotment",
                    "Step 10 | Benefit",
                    "Monthly SNAP Benefit",
                    (
                        _fmt_cents_two_dec(det_curr.monthly_amount_cents)
                        if det_curr.status == "ELIGIBLE"
                        else det_curr.status
                    ),
                    (
                        _fmt_cents_two_dec(det_comp.monthly_amount_cents)
                        if det_comp.status == "ELIGIBLE"
                        else det_comp.status
                    )
                    if det_comp
                    else None,
                    "max(min_allotment_1_2_cents, max_allotment - 30%_net) when eligible",
                    "max_allotment, expected_contribution, eligibility gates",
                    5,
                    1,
                ),
            ]
            # The stored figure each step reads, so a step shows that figure's own quote and
            # source, checked by the figure-in-quote test. A step that works something out from
            # other steps has no figure of its own, so it shows its citation and no quote.
            figure_keys: dict[str, list[tuple[str, str]]] = {
                "gross_limit": [
                    ("snap_gross_limit_bps", "tier:aged_disabled_or_dep_care"),
                    ("snap_gross_limit_bps", "tier:earned_income"),
                    ("snap_gross_limit_bps", "tier:general"),
                    ("snap_gross_limit_bps", "default"),
                ],
                "earned_income_deduction": [("earned_income_deduction_bps", "default")],
                "standard_deduction": [("standard_deduction_cents", f"hh_size:{min(6, max(1, hh_size))}")],
                "excess_shelter_deduction": [("excess_shelter_cap_cents", "default")],
                "net_limit": [
                    ("fpl_100_monthly_cents", f"snap_fy:hh_size:{min(8, max(1, hh_size))}"),
                    ("fpl_100_monthly_cents", f"hh_size:{min(8, max(1, hh_size))}"),
                ],
                "expected_contribution": [("benefit_reduction_rate_bps", "default")],
                "max_allotment": [("max_allotment_cents", f"hh_size:{min(8, max(1, hh_size))}")],
            }
            node_figures = self._repo.resolve_parameters(
                jurisdiction=req.jurisdiction,
                as_of=req.as_of_date,
                keys_and_dimensions=[k for keys in figure_keys.values() for k in keys],
            )
            for nid, short_l, title, v_curr, v_comp, formula, reads, col, row in snap_blueprint:
                cite = ws_curr[nid].citation if nid in ws_curr else default_cite
                candidates = [
                    node_figures[k] for k in figure_keys.get(nid, []) if k in node_figures
                ]
                figure = next(
                    (f for f in candidates if f.citation == cite),
                    candidates[0] if candidates else None,
                )
                quote = figure.source_quote if figure is not None else None
                diff_note = "Single effective date selected."
                if v_comp is not None and req.compare_as_of_date is not None:
                    if v_curr == v_comp:
                        comp_iso = req.compare_as_of_date.isoformat()
                        diff_note = f"Unchanged vs. {comp_iso} ({v_comp})."
                    else:
                        diff_note = (
                            f"Changed from {v_comp} on {req.compare_as_of_date.isoformat()} "
                            f"to {v_curr} on {req.as_of_date.isoformat()}."
                        )
                nodes.append(
                    RuleMapNode(
                        node_id=f"snap.{nid}",
                        short_label=short_l,
                        title=title,
                        value_display=v_curr,
                        compare_value_display=v_comp,
                        diff_note=diff_note,
                        coded_formula=formula,
                        reads_from=reads,
                        citation=figure.citation if figure is not None else cite,
                        verbatim_quote=quote,
                        quote_check_passed=(
                            verify_parameter_against_quote(figure)[0] if figure is not None else None
                        ),
                        figure_year_note=(
                            figure_year_note(figure, req.as_of_date) if figure is not None else None
                        ),
                        effective_dates=(
                            f"{figure.effective_from.isoformat()} to "
                            f"{figure.effective_to.isoformat() if figure.effective_to else 'Open'}"
                            if figure is not None
                            else default_dates
                        ),
                        source_url=figure.source_url if figure is not None else default_url,
                        col=col,
                        row=row,
                    )
                )
            snap_edges = [
                ("snap.hh_size", "snap.gross_limit"),
                ("snap.hh_size", "snap.standard_deduction"),
                ("snap.hh_size", "snap.net_limit"),
                ("snap.hh_size", "snap.max_allotment"),
                ("snap.gross_income", "snap.earned_income_deduction"),
                ("snap.gross_income", "snap.net_income"),
                ("snap.earned_income_deduction", "snap.excess_shelter_deduction"),
                ("snap.standard_deduction", "snap.excess_shelter_deduction"),
                ("snap.earned_income_deduction", "snap.net_income"),
                ("snap.standard_deduction", "snap.net_income"),
                ("snap.excess_shelter_deduction", "snap.net_income"),
                ("snap.gross_limit", "snap.final_allotment"),
                ("snap.net_income", "snap.expected_contribution"),
                ("snap.net_income", "snap.final_allotment"),
                ("snap.net_limit", "snap.final_allotment"),
                ("snap.expected_contribution", "snap.final_allotment"),
                ("snap.max_allotment", "snap.final_allotment"),
            ]
            edges = [RuleMapEdge(from_id=a, to_id=b) for a, b in snap_edges]
        else:
            prev_id: str | None = None
            for idx, w in enumerate(det_curr.worksheet):
                nid = f"{req.program.lower().replace(' ', '_')}.{w.step}"
                v_curr = _fmt_cents_two_dec(w.amount_cents)
                v_comp = (
                    _fmt_cents_two_dec(ws_comp[w.step].amount_cents) if w.step in ws_comp else None
                )
                diff_note = (
                    f"Changed from {v_comp} on {req.compare_as_of_date.isoformat()}."
                    if (v_comp is not None and v_comp != v_curr and req.compare_as_of_date)
                    else (f"Unchanged ({v_comp})." if v_comp is not None else "Active rule value.")
                )
                nodes.append(
                    RuleMapNode(
                        node_id=nid,
                        short_label=f"Step {idx + 1}",
                        title=w.label,
                        value_display=v_curr,
                        compare_value_display=v_comp,
                        diff_note=diff_note,
                        coded_formula=w.label,
                        reads_from=prev_id or "Household & tax unit facts",
                        citation=w.citation,
                        # A step of another program names no stored figure here, so it shows
                        # its citation only, never a quote taken from another chapter.
                        verbatim_quote=None,
                        quote_check_passed=None,
                        effective_dates=default_dates,
                        source_url=default_url,
                        col=idx,
                        row=0,
                    )
                )
                if prev_id is not None:
                    edges.append(RuleMapEdge(from_id=prev_id, to_id=nid))
                prev_id = nid

        cliff_summary: str | None = None
        denial_core: list[str] = []
        if req.program == "SNAP":
            cliff = solve_snap_gross_income_cliff(self._repo, req.members, case_curr)
            if (
                cliff.currently_eligible
                and cliff.max_safe_additional_wages_cents is not None
                and cliff.cliff_trigger_monthly_wages_cents is not None
            ):
                cliff_summary = (
                    f"This household can earn up to "
                    f"{_fmt_cents_two_dec(cliff.max_safe_additional_wages_cents)} more a month and stay "
                    f"eligible; eligibility ends at "
                    f"{_fmt_cents_two_dec(cliff.cliff_trigger_monthly_wages_cents)} a month in wages."
                )
            else:
                z3_den = prove_snap_denial_unsat_core(self._repo, req.members, case_curr)
                denial_core = z3_den.violated_rule_ids

        curr_disp = (
            f"{_fmt_cents_two_dec(det_curr.monthly_amount_cents)}/mo"
            if det_curr.monthly_amount_cents > 0
            else (
                f"{_fmt_cents_two_dec(det_curr.annual_amount_cents)}/yr"
                if det_curr.annual_amount_cents > 0
                else det_curr.status
            )
        )
        comp_disp = None
        if det_comp is not None:
            comp_disp = (
                f"{_fmt_cents_two_dec(det_comp.monthly_amount_cents)}/mo"
                if det_comp.monthly_amount_cents > 0
                else (
                    f"{_fmt_cents_two_dec(det_comp.annual_amount_cents)}/yr"
                    if det_comp.annual_amount_cents > 0
                    else det_comp.status
                )
            )

        return RuleMapResponse(
            program=req.program,
            jurisdiction=req.jurisdiction,
            jurisdiction_chain=ev_curr.jurisdiction_chain,
            as_of_date=req.as_of_date,
            compare_as_of_date=req.compare_as_of_date,
            is_past_version=is_past,
            latest_effective_from=latest_eff,
            headline_status=det_curr.status,
            headline_benefit_display=curr_disp,
            compare_benefit_display=comp_disp,
            nodes=nodes,
            edges=edges,
            snap_cliff_summary=cliff_summary,
            snap_denial_unsat_core=denial_core,
        )
