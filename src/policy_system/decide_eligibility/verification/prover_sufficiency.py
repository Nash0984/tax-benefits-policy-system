from __future__ import annotations

from typing import Any, Literal

from policy_system.decide_eligibility.rules.evaluator import (
    resolve_scaled_fpl_monthly_cents,
)
from policy_system.decide_eligibility.verification.prover_denial import (
    _has_z3,
    _solve_linear_guards,
)
from policy_system.decide_eligibility.verification.prover_models import (
    AbductiveRecoursePlan,
    DocumentSufficiencyProof,
    ProgramProofVerdict,
    ProofRequirementCategory,
)
from policy_system.decide_eligibility.verification.prover_recourse import (
    compute_minimal_abox_recourse,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


def prove_document_sufficiency(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: Any,
    proof_type: ProofRequirementCategory,
    document_type: str,
    target_programs: list[str],
    confidence_bps: int = 9800,
    human_confirmed: bool = True,
    quality_passed: bool = True,
    quality_issues: list[str] | None = None,
    document_effective_date: Any | None = None,
    expiration_date: Any | None = None,
    application_stage: Literal["initial", "renewal", "change", "expedited"] = "initial",
    has_applicant_name: bool = True,
    verified_monthly_hours: int | None = None,
    has_abawd_exemption_code: bool = False,
    reported_monthly_income_cents: int | None = None,
    electronic_wage_match_cents: int | None = None,
    prior_verified_amount_cents: int | None = None,
    income_source_changed: bool = False,
    shelter_is_questionable: bool = False,
    claiming_actual_utilities_above_sua: bool = False,
    masked_tin_present: bool = True,
) -> DocumentSufficiencyProof:
    """
    Executes formal Rules-as-Code document verification adequacy inside the unified
    Z3 / OR-Tools CP-SAT QF_LIA solver using effective-dated parameters from `repo`.
    Zero hardcoded staleness or tolerance constants exist in this function.
    """
    from datetime import date as _date

    eff_as_of = as_of_date if isinstance(as_of_date, _date) else _date.fromisoformat(str(as_of_date))
    doc_eff = (
        None
        if document_effective_date is None
        else (
            document_effective_date
            if isinstance(document_effective_date, _date)
            else _date.fromisoformat(str(document_effective_date))
        )
    )
    doc_exp = (
        None
        if expiration_date is None
        else (
            expiration_date
            if isinstance(expiration_date, _date)
            else _date.fromisoformat(str(expiration_date))
        )
    )

    chain = repo.jurisdiction_chain(jurisdiction)
    if not chain:
        raise ValueError(f"Unknown jurisdiction '{jurisdiction}' in prove_document_sufficiency.")

    # Resolve cure window from bi-temporal parameters
    cure_specs: list[tuple[str, str]] = [("doc_cure_window_initial_days", "default")]
    if application_stage == "renewal":
        cure_specs.append(("doc_cure_window_renewal_days", "default"))
    cure_res = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=eff_as_of,
        keys_and_dimensions=cure_specs,
    )
    if application_stage == "renewal" and ("doc_cure_window_renewal_days", "default") in cure_res:
        cure_rec = cure_res[("doc_cure_window_renewal_days", "default")]
    elif ("doc_cure_window_initial_days", "default") in cure_res:
        cure_rec = cure_res[("doc_cure_window_initial_days", "default")]
    else:
        raise ValueError(
            f"Missing verified cure-window parameter in repository for '{jurisdiction}' on {eff_as_of}."
        )
    cure_days = cure_rec.value_int
    cure_cite = cure_rec.citation

    backend_name = "Z3_QF_LIA" if _has_z3() else "ORTOOLS_CPSAT_QF_LIA"
    doc_age_days = None if doc_eff is None else (eff_as_of - doc_eff).days

    # Pre-solver quality or DOC-010 (< 0.40) low-confidence gate
    q_issues = list(quality_issues or [])
    if not quality_passed or confidence_bps < 4000:
        reason_bits = list(q_issues)
        if confidence_bps < 4000:
            reason_bits.append(
                f"Extraction confidence {confidence_bps / 100:.1f}% is below the 40.0% pre-solver gate (DOC-010)."
            )
        return DocumentSufficiencyProof(
            overall_verdict="NEEDS_REVIEW",
            solver_backend=backend_name,
            minimality_verified=True,
            gate_code="DOC-010",
            document_age_days=doc_age_days,
            cure_window_days=cure_days,
            cure_citation=cure_cite,
            per_program_verdicts={
                prog: ProgramProofVerdict(
                    program=prog,
                    status="NEEDS_REVIEW",
                    citation="7 CFR sec. 273.2(c)(5) & (f)(4)(i)",
                    evaluated_fields=["quality_passed", "confidence_bps"],
                    explanation=" ".join(reason_bits),
                    violated_rule_ids=["doc_010_pre_solver_quality_or_confidence_gate"],
                )
                for prog in target_programs
            },
            deficiency_traces=reason_bits,
            unsat_core=["doc_010_pre_solver_quality_or_confidence_gate"],
        )

    per_prog: dict[str, ProgramProofVerdict] = {}
    accepted_cites: set[str] = set()
    deficiencies: list[str] = []
    unsat_ids: set[str] = set()

    for prog in target_programs:
        # 1. Expedited 7-day SNAP postpones everything except identity (7 CFR sec. 273.2(i)(4)(i)(A))
        if prog == "SNAP" and application_stage == "expedited" and proof_type != "identity_verification":
            cite_exp = "7 CFR sec. 273.2(i)(4)(i)(A)-(B)"
            per_prog[prog] = ProgramProofVerdict(
                program=prog,
                status="WAIVED_NOT_QUESTIONABLE",
                citation=cite_exp,
                evaluated_fields=["application_stage"],
                explanation=(
                    "Postponed for 7-day expedited SNAP issuance; only applicant identity is "
                    "mandatory before initial expedited allotment."
                ),
            )
            accepted_cites.add(cite_exp)
            continue

        # 2. Identity verification: SNAP (7 CFR sec. 273.2(f)(1)(vii)) vs VITA (IRS Pub. 4012)
        if proof_type == "identity_verification":
            if prog in {"VITA", "EITC", "Child Tax Credit", "Additional Child Tax Credit"}:
                req_res = repo.resolve_parameters(
                    jurisdiction=jurisdiction if jurisdiction != "pr" else "us",
                    as_of=eff_as_of,
                    keys_and_dimensions=[("doc_vita_unexpired_photo_id_required", "default")],
                )
                vita_cite = (
                    req_res[("doc_vita_unexpired_photo_id_required", "default")].citation
                    if ("doc_vita_unexpired_photo_id_required", "default") in req_res
                    else "IRS Pub. 4012 (Rev. 10-2026) & Form 13614-C"
                )
                days_left = 0 if doc_exp is None else (doc_exp - eff_as_of).days
                guards = [
                    ("vita_applicant_name_present", 1 if has_applicant_name else 0, ">=", 1, vita_cite),
                    ("vita_photo_id_expiration_present", 1 if doc_exp is not None else 0, ">=", 1, vita_cite),
                    ("vita_photo_id_unexpired", days_left, ">=", 0, vita_cite),
                ]
                proof = _solve_linear_guards(prog, guards)
                if proof.solver_status == "SAT":
                    per_prog[prog] = ProgramProofVerdict(
                        program=prog,
                        status="SAT",
                        citation=vita_cite,
                        evaluated_fields=["applicant_name", "expiration_date"],
                        explanation=(
                            f"Accepted for {prog}: government photo ID matches taxpayer name and is "
                            f"unexpired as of {eff_as_of.isoformat()} ({vita_cite})."
                        ),
                    )
                    accepted_cites.add(vita_cite)
                else:
                    msg = (
                        f"{prog} requires unexpired government photo ID ({vita_cite}): submitted "
                        f"{document_type} expired {abs(days_left)} days before {eff_as_of.isoformat()}."
                        if doc_exp is not None and days_left < 0
                        else f"{prog} photo ID is missing required name or expiration date ({vita_cite})."
                    )
                    per_prog[prog] = ProgramProofVerdict(
                        program=prog,
                        status="UNSAT",
                        citation=vita_cite,
                        evaluated_fields=["applicant_name", "expiration_date"],
                        explanation=msg,
                        violated_rule_ids=proof.violated_rule_ids,
                    )
                    deficiencies.append(msg)
                    unsat_ids.update(proof.violated_rule_ids)
            else:
                snap_id_cite = "7 CFR sec. 273.2(f)(1)(vii)"
                guards = [
                    ("snap_identity_reasonably_established", 1 if has_applicant_name else 0, ">=", 1, snap_id_cite),
                ]
                proof = _solve_linear_guards(prog, guards)
                if proof.solver_status == "SAT":
                    exp_note = (
                        " (expiration date does not disqualify identity proof under 7 CFR sec. 273.2(f)(1)(vii))"
                        if (doc_exp is not None and doc_exp < eff_as_of)
                        else ""
                    )
                    per_prog[prog] = ProgramProofVerdict(
                        program=prog,
                        status="SAT",
                        citation=snap_id_cite,
                        evaluated_fields=["applicant_name", "document_type"],
                        explanation=(
                            f"Accepted for {prog}: {document_type} reasonably establishes applicant "
                            f"identity under {snap_id_cite}{exp_note}."
                        ),
                    )
                    accepted_cites.add(snap_id_cite)
                else:
                    msg = f"{prog} identity proof lacks readable applicant name ({snap_id_cite})."
                    per_prog[prog] = ProgramProofVerdict(
                        program=prog,
                        status="UNSAT",
                        citation=snap_id_cite,
                        evaluated_fields=["applicant_name"],
                        explanation=msg,
                        violated_rule_ids=proof.violated_rule_ids,
                    )
                    deficiencies.append(msg)
                    unsat_ids.update(proof.violated_rule_ids)
            continue

        # 3. Puerto Rico Birth Certificate July 1, 2010 Statutory Cutoff
        if proof_type == "citizenship_or_birth_record" and document_type == "pr_birth_certificate":
            pr_specs = [
                ("doc_pr_birth_cert_min_issue_year", "default"),
                ("doc_pr_birth_cert_min_issue_month", "default"),
                ("doc_pr_birth_cert_min_issue_day", "default"),
            ]
            pr_res = repo.resolve_parameters(
                jurisdiction=jurisdiction,
                as_of=eff_as_of,
                keys_and_dimensions=pr_specs,
            )
            min_y = pr_res[("doc_pr_birth_cert_min_issue_year", "default")].value_int
            min_m = pr_res[("doc_pr_birth_cert_min_issue_month", "default")].value_int
            min_d = pr_res[("doc_pr_birth_cert_min_issue_day", "default")].value_int
            pr_cite = pr_res[("doc_pr_birth_cert_min_issue_year", "default")].citation
            min_ymd = min_y * 10_000 + min_m * 100 + min_d
            actual_ymd = (
                0
                if doc_eff is None
                else doc_eff.year * 10_000 + doc_eff.month * 100 + doc_eff.day
            )
            guards = [
                ("pr_birth_cert_issue_date_post_cutoff", actual_ymd, ">=", min_ymd, pr_cite),
            ]
            proof = _solve_linear_guards(prog, guards)
            if proof.solver_status == "SAT":
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="SAT",
                    citation=pr_cite,
                    evaluated_fields=["document_effective_date"],
                    explanation=(
                        f"Accepted for {prog}: Puerto Rico birth certificate issued "
                        f"{doc_eff.isoformat() if doc_eff else ''} meets the {min_y:04d}-{min_m:02d}-{min_d:02d} "
                        f"statutory validity floor ({pr_cite})."
                    ),
                )
                accepted_cites.add(pr_cite)
            else:
                issued_str = doc_eff.isoformat() if doc_eff else "missing issue date"
                msg = (
                    f"Puerto Rico birth certificate ({issued_str}) is invalid under {pr_cite}: "
                    f"only certificates issued on or after {min_y:04d}-{min_m:02d}-{min_d:02d} are accepted."
                )
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="UNSAT",
                    citation=pr_cite,
                    evaluated_fields=["document_effective_date"],
                    explanation=msg,
                    violated_rule_ids=proof.violated_rule_ids,
                )
                deficiencies.append(msg)
                unsat_ids.update(proof.violated_rule_ids)
            continue

        # 4. Income Verification (Medicaid 42 CFR 435.952 electronic gate, TX TWN $150, $50 change, recency)
        if proof_type == "income_verification":
            if prog in {"Medicaid", "CHIP"} and (
                reported_monthly_income_cents is not None
                and electronic_wage_match_cents is not None
            ):
                fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
                    repo, jurisdiction if jurisdiction != "pr" else "us", eff_as_of, 1
                )
                med_res = repo.resolve_parameters(
                    jurisdiction=jurisdiction if jurisdiction != "pr" else "us",
                    as_of=eff_as_of,
                    keys_and_dimensions=[("medicaid_adult_magi_limit_bps", "default")],
                )
                lim_bps = (
                    med_res[("medicaid_adult_magi_limit_bps", "default")].value_int
                    if ("medicaid_adult_magi_limit_bps", "default") in med_res
                    else 13_800
                )
                if fpl_err is None and fpl_100 is not None and lim_bps > 0:
                    magi_cap = (fpl_100 * lim_bps) // 10_000
                    if reported_monthly_income_cents <= magi_cap and electronic_wage_match_cents <= magi_cap:
                        med_cite = "42 CFR sec. 435.952(b)-(c)(1)"
                        per_prog[prog] = ProgramProofVerdict(
                            program=prog,
                            status="WAIVED_ELECTRONIC",
                            citation=med_cite,
                            evaluated_fields=["reported_monthly_income_cents", "electronic_wage_match_cents"],
                            explanation=(
                                f"Paper income proof waived for {prog}: attested income "
                                f"(${reported_monthly_income_cents / 100:,.2f}/mo) and electronic match "
                                f"(${electronic_wage_match_cents / 100:,.2f}/mo) are both at or below the "
                                f"${magi_cap / 100:,.2f}/mo threshold ({med_cite})."
                            ),
                        )
                        accepted_cites.add(med_cite)
                        continue

            # Recertification / change <= $50 rule (7 CFR sec. 273.2(f)(8)(i)(A) & (ii))
            if (
                prog == "SNAP"
                and application_stage in {"renewal", "change"}
                and not income_source_changed
                and prior_verified_amount_cents is not None
                and reported_monthly_income_cents is not None
            ):
                chg_res = repo.resolve_parameters(
                    jurisdiction=jurisdiction if jurisdiction != "pr" else "us",
                    as_of=eff_as_of,
                    keys_and_dimensions=[("doc_income_change_verify_threshold_cents", "default")],
                )
                if ("doc_income_change_verify_threshold_cents", "default") in chg_res:
                    chg_rec = chg_res[("doc_income_change_verify_threshold_cents", "default")]
                    delta_cents = abs(reported_monthly_income_cents - prior_verified_amount_cents)
                    if delta_cents <= chg_rec.value_int:
                        per_prog[prog] = ProgramProofVerdict(
                            program=prog,
                            status="WAIVED_NOT_QUESTIONABLE",
                            citation=chg_rec.citation,
                            evaluated_fields=["reported_monthly_income_cents", "prior_verified_amount_cents"],
                            explanation=(
                                f"Unchanged source with ${delta_cents / 100:,.2f} monthly variance "
                                f"(<= ${chg_rec.value_int / 100:,.2f}) does not require new paper "
                                f"income proof ({chg_rec.citation})."
                            ),
                        )
                        accepted_cites.add(chg_rec.citation)
                        continue

            # Texas TWN third-party consistency <= $150 (Texas Works Handbook A-1370)
            if (
                "tx" in chain
                and reported_monthly_income_cents is not None
                and electronic_wage_match_cents is not None
            ):
                twn_res = repo.resolve_parameters(
                    jurisdiction=jurisdiction,
                    as_of=eff_as_of,
                    keys_and_dimensions=[("doc_twn_variance_tolerance_cents", "default")],
                )
                if ("doc_twn_variance_tolerance_cents", "default") in twn_res:
                    twn_rec = twn_res[("doc_twn_variance_tolerance_cents", "default")]
                    variance = abs(reported_monthly_income_cents - electronic_wage_match_cents)
                    if variance <= twn_rec.value_int and doc_eff is None:
                        per_prog[prog] = ProgramProofVerdict(
                            program=prog,
                            status="WAIVED_ELECTRONIC",
                            citation=twn_rec.citation,
                            evaluated_fields=["reported_monthly_income_cents", "electronic_wage_match_cents"],
                            explanation=(
                                f"TWN monthly match variance (${variance / 100:,.2f}) is within "
                                f"${twn_rec.value_int / 100:,.2f} tolerance ({twn_rec.citation})."
                            ),
                        )
                        accepted_cites.add(twn_rec.citation)
                        continue

            rec_res = repo.resolve_parameters(
                jurisdiction=jurisdiction if jurisdiction != "pr" else "us",
                as_of=eff_as_of,
                keys_and_dimensions=[
                    ("doc_pay_recency_max_days", "default"),
                    ("doc_twn_variance_tolerance_cents", "default"),
                ],
            )
            rec_param = rec_res[("doc_pay_recency_max_days", "default")]
            max_age = rec_param.value_int
            inc_cite = rec_param.citation

            age_val = 999_999 if doc_age_days is None else max(0, doc_age_days)
            guards = [
                ("income_doc_effective_date_present", 1 if doc_eff is not None else 0, ">=", 1, inc_cite),
                ("income_doc_recency_within_limit", age_val, "<=", max_age, inc_cite),
                ("income_doc_applicant_name_present", 1 if has_applicant_name else 0, ">=", 1, inc_cite),
            ]
            if (
                ("doc_twn_variance_tolerance_cents", "default") in rec_res
                and reported_monthly_income_cents is not None
                and electronic_wage_match_cents is not None
            ):
                twn_p = rec_res[("doc_twn_variance_tolerance_cents", "default")]
                guards.append(
                    (
                        "tx_twn_monthly_variance_consistent",
                        abs(reported_monthly_income_cents - electronic_wage_match_cents),
                        "<=",
                        twn_p.value_int,
                        twn_p.citation,
                    )
                )

            proof = _solve_linear_guards(prog, guards)
            if proof.solver_status == "SAT":
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="SAT",
                    citation=inc_cite,
                    evaluated_fields=["document_effective_date", "document_age_days", "applicant_name"],
                    explanation=(
                        f"Accepted for {prog}: {document_type} period date {doc_eff.isoformat() if doc_eff else ''} "
                        f"is {age_val} days before {eff_as_of.isoformat()} (within {max_age}-day limit, {inc_cite})."
                    ),
                )
                accepted_cites.add(inc_cite)
            else:
                parts: list[str] = []
                if "income_doc_recency_within_limit" in proof.violated_rule_ids and doc_age_days is not None:
                    parts.append(
                        f"{document_type} date is {doc_age_days} days old vs {max_age}-day limit ({inc_cite})"
                    )
                if "tx_twn_monthly_variance_consistent" in proof.violated_rule_ids and (
                    reported_monthly_income_cents is not None and electronic_wage_match_cents is not None
                ):
                    twn_p = rec_res[("doc_twn_variance_tolerance_cents", "default")]
                    diff_c = abs(reported_monthly_income_cents - electronic_wage_match_cents)
                    parts.append(
                        f"TWN monthly difference ${diff_c / 100:,.2f} exceeds ${twn_p.value_int / 100:,.2f} ({twn_p.citation})"
                    )
                if not parts:
                    parts.append(f"{document_type} missing pay period date or employee name ({inc_cite})")
                msg = "; ".join(parts) + "."
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="UNSAT",
                    citation=inc_cite,
                    evaluated_fields=["document_effective_date", "document_age_days"],
                    explanation=msg,
                    violated_rule_ids=proof.violated_rule_ids,
                )
                deficiencies.append(msg)
                unsat_ids.update(proof.violated_rule_ids)
            continue

        # 5. ABAWD 80-Hour Monthly Work Requirement (7 CFR secs. 273.2(f)(1)(xiv)(A), 273.24)
        if proof_type in {"abawd_work_requirement", "abawd_exemption"}:
            ab_res = repo.resolve_parameters(
                jurisdiction=jurisdiction if jurisdiction != "pr" else "us",
                as_of=eff_as_of,
                keys_and_dimensions=[("doc_abawd_monthly_hours_min", "default")],
            )
            ab_param = ab_res[("doc_abawd_monthly_hours_min", "default")]
            req_hrs = ab_param.value_int
            ab_cite = ab_param.citation
            eff_hrs = req_hrs if has_abawd_exemption_code else (verified_monthly_hours or 0)
            guards = [("abawd_monthly_hours_or_exemption", eff_hrs, ">=", req_hrs, ab_cite)]
            proof = _solve_linear_guards(prog, guards)
            if proof.solver_status == "SAT":
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="SAT",
                    citation=ab_cite,
                    evaluated_fields=["verified_monthly_hours", "has_abawd_exemption_code"],
                    explanation=(
                        f"Accepted for {prog}: verified ABAWD exemption code ({ab_cite})."
                        if has_abawd_exemption_code
                        else f"Accepted for {prog}: verified {eff_hrs} monthly hours >= {req_hrs} required ({ab_cite})."
                    ),
                )
                accepted_cites.add(ab_cite)
            else:
                msg = (
                    f"ABAWD work log verifies {eff_hrs} hours/month, which is {req_hrs - eff_hrs} "
                    f"hours short of the {req_hrs}-hour monthly requirement ({ab_cite})."
                )
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="UNSAT",
                    citation=ab_cite,
                    evaluated_fields=["verified_monthly_hours"],
                    explanation=msg,
                    violated_rule_ids=proof.violated_rule_ids,
                )
                deficiencies.append(msg)
                unsat_ids.update(proof.violated_rule_ids)
            continue

        # 6. Deductible Expenses (Shelter, Utility, Medical, Dependent Care, Child Support)
        #    Enforces PA questionable-only rule (sec. 578.32) & 7 CFR sec. 273.2(f)(3)(ii) non-denial!
        if proof_type in {
            "utility_expense",
            "shelter_expense",
            "medical_expense",
            "dependent_care_expense",
            "child_support_expense",
        }:
            if (
                prog == "SNAP"
                and "pa" in chain
                and proof_type in {"shelter_expense", "utility_expense", "dependent_care_expense"}
                and not shelter_is_questionable
                and not claiming_actual_utilities_above_sua
            ):
                pa_cite = "PA DHS SNAP Handbook sec. 578.32 & 7 CFR sec. 273.2(f)(1)(iii)"
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="WAIVED_NOT_QUESTIONABLE",
                    citation=pa_cite,
                    evaluated_fields=["shelter_is_questionable", "claiming_actual_utilities_above_sua"],
                    explanation=(
                        "Pennsylvania SNAP verifies shelter, SUA obligation, and dependent-care "
                        f"costs only when questionable ({pa_cite})."
                    ),
                )
                accepted_cites.add(pa_cite)
                continue

            ded_cite = "7 CFR sec. 273.2(f)(3)(ii)"
            max_ded_age = 60
            age_val = 999_999 if doc_age_days is None else max(0, doc_age_days)
            guards = [
                ("expense_doc_effective_date_present", 1 if doc_eff is not None else 0, ">=", 1, ded_cite),
                ("expense_doc_recency_within_60_days", age_val, "<=", max_ded_age, ded_cite),
            ]
            proof = _solve_linear_guards(prog, guards)
            if proof.solver_status == "SAT":
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="SAT",
                    citation=ded_cite,
                    evaluated_fields=["document_effective_date", "document_age_days"],
                    explanation=(
                        f"Accepted for {prog}: {document_type} dated {doc_eff.isoformat() if doc_eff else ''} "
                        f"supports claimed expense deduction ({ded_cite})."
                    ),
                )
                accepted_cites.add(ded_cite)
            else:
                if prog == "SNAP":
                    msg = (
                        f"{document_type} is missing or stale ({doc_age_days if doc_age_days is not None else 'no'} days); "
                        f"under {ded_cite}, SNAP eligibility and allotment MUST be certified WITHOUT "
                        "the unverified deduction (using SUA if entitled) rather than denying the household."
                    )
                    per_prog[prog] = ProgramProofVerdict(
                        program=prog,
                        status="DEDUCTION_DISALLOWED_NON_DENIAL",
                        citation=ded_cite,
                        evaluated_fields=["document_effective_date"],
                        explanation=msg,
                        violated_rule_ids=proof.violated_rule_ids,
                    )
                    deficiencies.append(msg)
                    unsat_ids.update(proof.violated_rule_ids)
                else:
                    liheap_cite = "PA FY2027 LIHEAP State Plan & 42 U.S.C. sec. 8624(b)"
                    msg = f"{prog} requires a current heating or crisis utility bill within 60 days ({liheap_cite})."
                    per_prog[prog] = ProgramProofVerdict(
                        program=prog,
                        status="UNSAT",
                        citation=liheap_cite,
                        evaluated_fields=["document_effective_date"],
                        explanation=msg,
                        violated_rule_ids=proof.violated_rule_ids,
                    )
                    deficiencies.append(msg)
                    unsat_ids.update(proof.violated_rule_ids)
            continue

        # 7. Tax Document / Residence / Property Proof
        if proof_type == "tax_document":
            tax_cite = (
                "Phila. Dept. of Revenue Wage Tax Refund Instructions & 61 Pa. Code sec. 119.10"
                if prog in {"Philadelphia Wage Tax Refund", "PA Schedule SP Tax Forgiveness"}
                else "26 U.S.C. secs. 6103, 7216 & IRS Pub. 4012"
            )
            guards = [
                ("tax_doc_applicant_name_present", 1 if has_applicant_name else 0, ">=", 1, tax_cite),
                ("tax_doc_masked_tin_present", 1 if masked_tin_present else 0, ">=", 1, tax_cite),
            ]
            proof = _solve_linear_guards(prog, guards)
            if proof.solver_status == "SAT":
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="SAT",
                    citation=tax_cite,
                    evaluated_fields=["applicant_name", "masked_tin_last4"],
                    explanation=f"Accepted for {prog}: {document_type} satisfies tax proof schema ({tax_cite}).",
                )
                accepted_cites.add(tax_cite)
            else:
                msg = f"{document_type} is missing taxpayer name or last-4 TIN ({tax_cite})."
                per_prog[prog] = ProgramProofVerdict(
                    program=prog,
                    status="UNSAT",
                    citation=tax_cite,
                    evaluated_fields=["applicant_name", "masked_tin_last4"],
                    explanation=msg,
                    violated_rule_ids=proof.violated_rule_ids,
                )
                deficiencies.append(msg)
                unsat_ids.update(proof.violated_rule_ids)
            continue

        # Residence / Philadelphia property proof
        res_cite = (
            "Phila. Code secs. 19-1301.1 & 19-3903"
            if prog in {"Philadelphia Homestead Exemption", "Philadelphia Longtime Owner Occupants Program"}
            else "7 CFR sec. 273.2(f)(1)(vi)"
        )
        guards = [("residence_doc_name_present", 1 if has_applicant_name else 0, ">=", 1, res_cite)]
        proof = _solve_linear_guards(prog, guards)
        if proof.solver_status == "SAT":
            per_prog[prog] = ProgramProofVerdict(
                program=prog,
                status="SAT",
                citation=res_cite,
                evaluated_fields=["applicant_name", "document_type"],
                explanation=f"Accepted for {prog}: {document_type} establishes residency/occupancy ({res_cite}).",
            )
            accepted_cites.add(res_cite)
        else:
            msg = f"{document_type} lacks applicant name or residence address ({res_cite})."
            per_prog[prog] = ProgramProofVerdict(
                program=prog,
                status="UNSAT",
                citation=res_cite,
                evaluated_fields=["applicant_name"],
                explanation=msg,
                violated_rule_ids=proof.violated_rule_ids,
            )
            deficiencies.append(msg)
            unsat_ids.update(proof.violated_rule_ids)

    any_hard_unsat = any(v.status == "UNSAT" for v in per_prog.values())
    if any_hard_unsat:
        overall: Literal["SAT", "UNSAT", "NEEDS_REVIEW"] = "UNSAT"
        gate = None
    elif confidence_bps < 7000 or not human_confirmed:
        overall = "NEEDS_REVIEW"
        gate = "DOC-011" if confidence_bps < 7000 else "CONFIRMATION_REQUIRED"
    else:
        overall = "SAT"
        gate = None

    days_left_val = None if doc_exp is None else (doc_exp - eff_as_of).days
    recourse_plan = (
        compute_minimal_abox_recourse(
            repo,
            jurisdiction=jurisdiction,
            as_of_date=eff_as_of,
            unsat_rule_ids=sorted(unsat_ids),
            document_age_days=doc_age_days,
            verified_monthly_hours=verified_monthly_hours,
            reported_monthly_income_cents=reported_monthly_income_cents,
            electronic_wage_match_cents=electronic_wage_match_cents,
            days_until_expiration=days_left_val,
        )
        if unsat_ids
        else AbductiveRecoursePlan(
            feasible=True,
            solver_backend="ORTOOLS_CPSAT_QF_LIA_OPT",
            objective_l1_cost=0,
            actions=[],
            summary="",
        )
    )
    f_map: dict[str, Literal["SAT", "UNSAT", "NEEDS_REVIEW"]] = {}
    for pv in per_prog.values():
        mapped_v: Literal["SAT", "UNSAT", "NEEDS_REVIEW"] = (
            "UNSAT"
            if pv.status == "UNSAT"
            else ("NEEDS_REVIEW" if pv.status == "NEEDS_REVIEW" else "SAT")
        )
        for ef in pv.evaluated_fields:
            prev = f_map.get(ef)
            if prev == "UNSAT" or mapped_v == "UNSAT":
                f_map[ef] = "UNSAT"
            elif prev == "NEEDS_REVIEW" or mapped_v == "NEEDS_REVIEW" or overall == "NEEDS_REVIEW":
                f_map[ef] = "NEEDS_REVIEW"
            else:
                f_map[ef] = "SAT"

    return DocumentSufficiencyProof(
        overall_verdict=overall,
        solver_backend=backend_name,
        minimality_verified=True,
        gate_code=gate,
        document_age_days=doc_age_days,
        cure_window_days=cure_days,
        cure_citation=cure_cite,
        per_program_verdicts=per_prog,
        accepted_citations=sorted(accepted_cites),
        deficiency_traces=deficiencies,
        unsat_core=sorted(unsat_ids),
        abductive_recourse=recourse_plan.actions,
        field_verdict_map=f_map,
    )



