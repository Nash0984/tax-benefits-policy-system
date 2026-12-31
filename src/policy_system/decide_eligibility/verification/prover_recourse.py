from __future__ import annotations

from datetime import date
from typing import Any

from policy_system.decide_eligibility.verification.prover_models import (
    AbductiveRecourseAction,
    AbductiveRecoursePlan,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def compute_minimal_abox_recourse(
    repo: PolicyRepositoryProtocol,
    *,
    jurisdiction: str,
    as_of_date: date,
    unsat_rule_ids: list[str],
    document_age_days: int | None = None,
    verified_monthly_hours: int | None = None,
    reported_monthly_income_cents: int | None = None,
    electronic_wage_match_cents: int | None = None,
    days_until_expiration: int | None = None,
) -> AbductiveRecoursePlan:
    """
    Solves a weighted L1-minimal integer linear counterfactual optimization in OR-Tools CP-SAT
    over mutable ABox leaf facts while keeping all bi-temporal statutory parameters fixed.
    """
    from ortools.sat.python import cp_model

    if not unsat_rule_ids:
        return AbductiveRecoursePlan(
            feasible=True,
            solver_backend="ORTOOLS_CPSAT_QF_LIA_OPT",
            objective_l1_cost=0,
            actions=[],
            summary="All constraints already satisfied (zero counterfactual delta required).",
        )

    eff_jur = jurisdiction if jurisdiction != "pr" else "us"
    p_res = repo.resolve_parameters(
        jurisdiction=eff_jur,
        as_of=as_of_date,
        keys_and_dimensions=[
            ("doc_pay_recency_max_days", "default"),
            ("doc_twn_variance_tolerance_cents", "default"),
            ("doc_abawd_monthly_hours_min", "default"),
        ],
    )
    pr_res = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of_date,
        keys_and_dimensions=[
            ("doc_pr_birth_cert_min_issue_year", "default"),
            ("doc_pr_birth_cert_min_issue_month", "default"),
            ("doc_pr_birth_cert_min_issue_day", "default"),
        ],
    )

    model = cp_model.CpModel()
    obj_terms: list[Any] = []
    specs: list[dict[str, Any]] = []

    for rid in sorted(set(unsat_rule_ids)):
        if rid == "abawd_monthly_hours_or_exemption":
            ab_rec = p_res[("doc_abawd_monthly_hours_min", "default")]
            req_h = int(ab_rec.value_int)
            cur_h = max(0, int(verified_monthly_hours or 0))
            var_h = model.new_int_var(0, 240, "cand_abawd_hours")
            delta_h = model.new_int_var(0, 240, "delta_abawd_hours")
            model.add(var_h >= req_h)
            model.add(delta_h >= var_h - cur_h)
            model.add(delta_h >= cur_h - var_h)
            obj_terms.append(delta_h * 10)
            specs.append(
                {
                    "rid": rid,
                    "name": "verified_monthly_hours",
                    "cur": cur_h,
                    "var": var_h,
                    "unit": "hours",
                    "cite": ab_rec.citation,
                    "fmt": lambda tgt, d, c=ab_rec.citation: (
                        f"Verify at least +{d} additional monthly work/training hours (reaching {tgt} hours/month) "
                        f"or submit 1 ABAWD exemption proof ({c})."
                    ),
                }
            )
        elif rid in {"income_doc_recency_within_limit", "income_doc_effective_date_present"}:
            rec_rec = p_res[("doc_pay_recency_max_days", "default")]
            max_d = int(rec_rec.value_int)
            cur_d = int(document_age_days if document_age_days is not None else max_d + 30)
            var_d = model.new_int_var(0, 3650, "cand_doc_age_days")
            delta_d = model.new_int_var(0, 3650, "delta_doc_age_days")
            model.add(var_d <= max_d)
            model.add(delta_d >= cur_d - var_d)
            model.add(delta_d >= var_d - cur_d)
            obj_terms.append(delta_d * 5)
            specs.append(
                {
                    "rid": rid,
                    "name": "document_age_days",
                    "cur": cur_d,
                    "var": var_d,
                    "unit": "days",
                    "cite": rec_rec.citation,
                    "fmt": lambda tgt, d, mx=max_d, c=rec_rec.citation: (
                        f"Upload a paystub or employer wage statement dated within the last {mx} days "
                        f"(reducing pay-period age by at least {abs(d)} days, {c})."
                    ),
                }
            )
        elif rid == "tx_twn_monthly_variance_consistent" and ("doc_twn_variance_tolerance_cents", "default") in p_res:
            twn_rec = p_res[("doc_twn_variance_tolerance_cents", "default")]
            tol_c = int(twn_rec.value_int)
            cur_var = abs(int(reported_monthly_income_cents or 0) - int(electronic_wage_match_cents or 0))
            var_v = model.new_int_var(0, 5_000_000, "cand_twn_variance_cents")
            delta_v = model.new_int_var(0, 5_000_000, "delta_twn_variance_cents")
            model.add(var_v <= tol_c)
            model.add(delta_v >= cur_var - var_v)
            model.add(delta_v >= var_v - cur_var)
            obj_terms.append(delta_v)
            specs.append(
                {
                    "rid": rid,
                    "name": "twn_monthly_variance_cents",
                    "cur": cur_var,
                    "var": var_v,
                    "unit": "cents",
                    "cite": twn_rec.citation,
                    "fmt": lambda tgt, d, tl=tol_c, c=twn_rec.citation: (
                        f"Reconcile at least ${abs(d) / 100:,.2f}/mo of the third-party wage variance "
                        f"(bringing variance <= ${tl / 100:,.2f}/mo) or attach an employer discrepancy note ({c})."
                    ),
                }
            )
        elif rid in {"vita_photo_id_unexpired", "vita_photo_id_expiration_present"}:
            cur_exp = int(days_until_expiration if days_until_expiration is not None else -1)
            var_e = model.new_int_var(-36500, 36500, "cand_days_until_exp")
            delta_e = model.new_int_var(0, 73000, "delta_days_until_exp")
            model.add(var_e >= 0)
            model.add(delta_e >= var_e - cur_exp)
            model.add(delta_e >= cur_exp - var_e)
            obj_terms.append(delta_e * 5)
            specs.append(
                {
                    "rid": rid,
                    "name": "days_until_expiration",
                    "cur": cur_exp,
                    "var": var_e,
                    "unit": "days",
                    "cite": "IRS Pub. 4012 (Rev. 10-2026) & Form 13614-C",
                    "fmt": lambda tgt, d: (
                        "Present an unexpired government photo ID for VITA tax preparation "
                        "(SNAP identity remains satisfied without renewal under 7 CFR sec. 273.2(f)(1)(vii))."
                    ),
                }
            )
        elif rid == "pr_birth_cert_issue_date_post_cutoff" and ("doc_pr_birth_cert_min_issue_year", "default") in pr_res:
            min_y = int(pr_res[("doc_pr_birth_cert_min_issue_year", "default")].value_int)
            min_m = int(pr_res[("doc_pr_birth_cert_min_issue_month", "default")].value_int)
            min_d = int(pr_res[("doc_pr_birth_cert_min_issue_day", "default")].value_int)
            pr_cite = pr_res[("doc_pr_birth_cert_min_issue_year", "default")].citation
            min_ymd = min_y * 10_000 + min_m * 100 + min_d
            var_ymd = model.new_int_var(min_ymd, 20351231, "cand_pr_issue_ymd")
            delta_ymd = model.new_int_var(0, 500000, "delta_pr_issue_ymd")
            model.add(delta_ymd == var_ymd - min_ymd)
            obj_terms.append(delta_ymd)
            specs.append(
                {
                    "rid": rid,
                    "name": "birth_certificate_issue_ymd",
                    "cur": 0,
                    "var": var_ymd,
                    "unit": "yyyymmdd",
                    "cite": pr_cite,
                    "fmt": lambda tgt, d, my=min_y, mm=min_m, md=min_d, c=pr_cite: (
                        f"Submit a replacement Puerto Rico birth certificate issued on or after "
                        f"{my:04d}-{mm:02d}-{md:02d} ({c})."
                    ),
                }
            )

    if not specs:
        return AbductiveRecoursePlan(
            feasible=True,
            solver_backend="ORTOOLS_CPSAT_QF_LIA_OPT",
            objective_l1_cost=0,
            actions=[],
            summary="Provide readable applicant name and required statutory form fields.",
        )

    model.minimize(sum(obj_terms))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 1.5
    status: Any = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return AbductiveRecoursePlan(
            feasible=False,
            solver_backend="ORTOOLS_CPSAT_QF_LIA_OPT",
            objective_l1_cost=0,
            actions=[],
            summary="No mutable ABox fact delta can satisfy statutory constraints.",
        )

    actions: list[AbductiveRecourseAction] = []
    for sp in specs:
        tgt_val = int(solver.value(sp["var"]))
        cur_val = int(sp["cur"])
        s_delta = tgt_val - cur_val
        actions.append(
            AbductiveRecourseAction(
                variable_name=sp["name"],
                current_value=cur_val,
                target_value=tgt_val,
                signed_delta=s_delta,
                unit=sp["unit"],
                violated_rule_id=sp["rid"],
                citation=sp["cite"],
                surgical_rfi_instruction=sp["fmt"](tgt_val, s_delta),
            )
        )

    return AbductiveRecoursePlan(
        feasible=True,
        solver_backend="ORTOOLS_CPSAT_QF_LIA_OPT",
        objective_l1_cost=int(round(solver.objective_value)),
        actions=actions,
        summary=" ".join(a.surgical_rfi_instruction for a in actions),
    )
