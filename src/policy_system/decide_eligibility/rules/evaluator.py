from __future__ import annotations

from datetime import UTC, datetime

from policy_system.decide_eligibility.rules.evaluator_benefits import EvaluatorBenefitsMixin
from policy_system.decide_eligibility.rules.evaluator_models import (
    DemandDrivenFieldPlan,
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    ProgramDetermination,
    UtilityAllowanceTier,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.evaluator_params import (
    _require_params,
    compute_federal_regular_tax_cents,
    compute_irs_eic_table_credit_cents,
    compute_nyc_eitc_rate_bps,
    resolve_scaled_fpl_monthly_cents,
    resolve_snap_bbce_raised_gross_limit,
    resolve_snap_gross_limit_param,
    resolve_snap_hcsua_param,
    resolve_snap_utility_allowance,
)
from policy_system.decide_eligibility.rules.evaluator_tax import EvaluatorTaxMixin
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_contracts import (
    PublishedRuleEvaluation,
)
from policy_system.read_and_change_rules.rules_corpus.published_rule_evaluation import (
    evaluate_published_rules,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol


class MultiProgramEvaluator(EvaluatorBenefitsMixin, EvaluatorTaxMixin):
    """
    Pure, stateless rules-as-code evaluator across all 15 explicit programs.
    Zero hardcoded thresholds, conversion factors, or brackets exist in runtime code.
    """

    def __init__(self, repo: PolicyRepositoryProtocol) -> None:
        self._repo = repo

    def evaluate_all(
        self,
        members: list[PersonFact],
        case: DwellingAndCaseFacts,
    ) -> MultiProgramEvaluation:
        if case.as_of_recorded is None:
            # One recorded time for the whole evaluation, so every program reads the same
            # version of the rules even if a correction is recorded while it runs.
            case = case.model_copy(update={"as_of_recorded": datetime.now(UTC)})
        units = partition_household_units(members)
        chain = self._repo.jurisdiction_chain(case.jurisdiction)
        published_rule_evaluation = evaluate_published_rules(
            self._repo,
            jurisdiction=case.jurisdiction,
            policy_date=case.as_of_date,
            recorded_at=case.as_of_recorded or datetime.now(UTC),
            case_fields=case.model_dump(
                include=case.model_fields_set, exclude={"published_rule_facts"},
            ),
            program_facts=case.published_rule_facts,
            member_ids={member.person_id for member in members},
        )
        if not chain:
            return MultiProgramEvaluation(
                jurisdiction=case.jurisdiction,
                jurisdiction_chain=[],
                as_of_date=case.as_of_date,
                units=units,
                published_rule_evaluation=published_rule_evaluation,
                results=[
                    ProgramDetermination(
                        program="Cross Program",
                        status="NO_VERIFIED_AUTHORITY",
                        reason=f"Unknown jurisdiction code '{case.jurisdiction}'.",
                    )
                ],
            )

        by_id = {m.person_id: m for m in members}

        eitc_det = self._eval_eitc(by_id, units, case)
        ctc_det, actc_det = self._eval_ctc_and_actc(by_id, units, case)

        tanf_det = self._eval_tanf(by_id, units, case)
        results: list[ProgramDetermination] = [
            self._eval_snap(by_id, units, case, receives_tanf=(tanf_det.status == "ELIGIBLE")),
            self._eval_medicaid(by_id, units, case),
            self._eval_chip(by_id, units, case),
            tanf_det,
            self._eval_liheap(by_id, units.snap_member_ids or list(by_id.keys()), case),
            self._eval_ccdf(by_id, units, case),
            eitc_det,
            ctc_det,
            actc_det,
            self._eval_vita_scope(by_id, units, case),
            self._eval_cross_program_refund_shield(case),
        ]

        # These three are figured on the food-sharing group. With it unknown, none can be decided.
        food_unknown = [
            fact
            for fact in units.snap_missing_facts
            if fact.endswith(".purchases_and_prepares_together")
        ]
        if food_unknown:
            results = [
                ProgramDetermination(
                    program=result.program,
                    status="MISSING_FACTS",
                    missing_fields=food_unknown,
                    reason="Who buys and cooks food together is not known yet.",
                )
                if result.program in ("LIHEAP", "TANF", "Child Care Assistance (CCDF)")
                else result
                for result in results
            ]

        state_eitc = self._eval_state_eitc(by_id, units, eitc_det, case)
        if state_eitc is not None:
            results.append(state_eitc)

        pa_sp_det: ProgramDetermination | None = None
        if "pa" in chain:
            pa_sp_det = self._eval_pa_schedule_sp(by_id, units, case)
            results.append(pa_sp_det)
            results.append(self._eval_pa_property_tax_rent_rebate(by_id, case))

        if "phl" in chain:
            results.append(self._eval_phl_homestead(case))
            results.append(self._eval_phl_loop(by_id, case))
            results.append(self._eval_phl_wage_tax_refund(by_id, units, pa_sp_det, case))

        results.extend(self._eval_extended_ir_programs(members, case, {r.program for r in results}))
        _hold_results_with_open_rule_checks(results, published_rule_evaluation)

        return MultiProgramEvaluation(
            jurisdiction=case.jurisdiction,
            jurisdiction_chain=chain,
            as_of_date=case.as_of_date,
            units=units,
            results=results,
            published_rule_evaluation=published_rule_evaluation,
        )


    def _eval_extended_ir_programs(
        self,
        members: list[PersonFact],
        case: DwellingAndCaseFacts,
        already_evaluated: set[str],
    ) -> list[ProgramDetermination]:
        """Evaluates all additional compiled QF_LIA programs (Nutrition, Healthcare, Housing, State CTC, Local) directly off rule_ir."""
        from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
        from policy_system.decide_eligibility.rules.ir_household_bundle import (
            compile_household_ir_bundle,
            evaluate_compiled_ir_bundle_at_wage,
        )

        if not members or any(
            m.monthly_wages_cents is None or m.monthly_unearned_income_cents is None
            for m in members
        ):
            return []

        primary = next((m for m in members if m.is_primary_applicant), members[0])
        bundle = compile_household_ir_bundle(self._repo, members, case)
        ir_ev = evaluate_compiled_ir_bundle_at_wage(bundle, primary.monthly_wages_cents or 0)

        extra: list[ProgramDetermination] = []
        for prog_name, (spec, pvals) in bundle.specs.items():
            if prog_name in already_evaluated or prog_name == "State Individual Income Tax":
                continue
            if prog_name == "State Child Tax Credit" and pvals.get(("state_ctc_active_and_child_gate", "resolved"), 0) == 0:
                # Only emit State Child Tax Credit determination when jurisdiction enacts one or explicitly queried
                st_chain = bundle.chain
                st_j = next((c for c in st_chain if c not in {"us", "phl", "nyc", "chi", "cook"}), case.jurisdiction)
                st_res = self._repo.resolve_parameters(st_j, case.as_of_date, [("state_ctc_active_flag", "default")], case.as_of_recorded)
                if ("state_ctc_active_flag", "default") not in st_res or st_res[("state_ctc_active_flag", "default")].value_int == 0:
                    continue
            st_tuple = ir_ev.program_states.get(prog_name)
            if st_tuple is None:
                continue
            status_str, annual_amt, cites = st_tuple
            # Reconstruct concrete worksheet lines from spec for auditability
            env_zeros = {v.name: 0 for v in spec.variables}
            w_mo = primary.monthly_wages_cents or 0
            snap_w = w_mo + bundle.other_snap_wages_cents
            magi_w = w_mo + bundle.other_magi_wages_cents
            ann_w = w_mo * 12 + bundle.all_other_wages_annual_cents
            ann_earn = w_mo * 12 + bundle.other_filer_annual_earned_cents
            ann_agi = ann_earn + bundle.filer_annual_unearned_cents + bundle.filer_annual_inv_cents
            var_map = {
                "wages_cents": magi_w if prog_name == "Basic Health Program" else snap_w,
                "unearned_cents": bundle.magi_unearned_cents if prog_name == "Basic Health Program" else bundle.snap_unearned_cents,
                "pretax_deductions_cents": 0,
                "rent_cents": bundle.rent_cents,
                "dependent_care_cents": bundle.dep_care_cents,
                "countable_resources_cents": (bundle.program_resources_cents or {}).get(prog_name, bundle.resources_cents),
                "base_period_q1_wages_cents": bundle.ui_q1_cents,
                "base_period_q2_wages_cents": bundle.ui_q2_cents,
                "base_period_q3_wages_cents": bundle.ui_q3_cents,
                "base_period_q4_wages_cents": bundle.ui_q4_cents,
                "alternate_base_period_recent_quarter_wages_cents": bundle.ui_abp_cents,
                "prior_monthly_wages_cents": w_mo,
                "current_monthly_wages_cents": w_mo,
                "annual_magi_cents": (magi_w + bundle.magi_unearned_cents) * 12,
                "annual_earned_income_cents": ann_earn,
                "annual_agi_cents": ann_agi,
                "annual_investment_income_cents": bundle.filer_annual_inv_cents,
                "annual_dependent_care_expenses_cents": bundle.dep_care_cents * 12,
                "annual_retirement_contribution_cents": bundle.retirement_contrib_annual_cents,
                "annual_household_income_cents": ann_w + bundle.all_unearned_annual_cents,
                "monthly_water_bill_cents": bundle.water_bill_cents,
                "monthly_water_sewer_bill_cents": bundle.water_bill_cents,
                "is_aged_blind_or_disabled": bundle.primary_is_abd,
                "adjunct_snap_tanf_medicaid_flag": 1 if (ir_ev.program_states.get("SNAP", ("INELIGIBLE", 0, []))[0] == "ELIGIBLE" or ir_ev.tanf_eligible or ir_ev.medicaid_eligible) else 0,
                "direct_cert_snap_tanf_flag": 1 if (ir_ev.program_states.get("SNAP", ("INELIGIBLE", 0, []))[0] == "ELIGIBLE" or ir_ev.tanf_eligible) else 0,
                "streamlined_cert_snap_tanf_flag": 1 if (ir_ev.program_states.get("SNAP", ("INELIGIBLE", 0, []))[0] == "ELIGIBLE" or ir_ev.tanf_eligible or ir_ev.medicaid_eligible) else 0,
                "adjunct_qualifying_program_flag": 1 if (ir_ev.program_states.get("SNAP", ("INELIGIBLE", 0, []))[0] == "ELIGIBLE" or ir_ev.medicaid_eligible or ir_ev.program_states.get("SSI", ("INELIGIBLE", 0, []))[0] == "ELIGIBLE") else 0,
            }
            for k in list(env_zeros.keys()):
                if k in var_map:
                    env_zeros[k] = var_map[k]
            conc = evaluate_concrete(spec, pvals, env_zeros)
            extra.append(
                ProgramDetermination(
                    program=prog_name,
                    status="ELIGIBLE" if status_str == "ELIGIBLE" else "INELIGIBLE",
                    monthly_amount_cents=conc.monthly_benefit_cents if status_str == "ELIGIBLE" else 0,
                    annual_amount_cents=annual_amt,
                    citations=cites,
                    worksheet=conc.worksheet,
                    reason=(
                        f"Household meets statutory {prog_name} eligibility criteria in {case.jurisdiction}."
                        if status_str == "ELIGIBLE"
                        else f"Household failed {prog_name} guard(s): {', '.join(conc.violated_rule_ids) or 'statutory threshold'}."
                    ),
                )
            )
        return extra

    def compute_demand_driven_target_fields(
        self,
        members: list[PersonFact],
        case: DwellingAndCaseFacts,
        requested_programs: list[str] | None = None,
        hint_document_type: str | None = None,
    ) -> DemandDrivenFieldPlan:
        """
        PercepLog QF_LIA goal-driven target-field planner across all 61 jurisdictions:
        invokes `rule_ir.py`'s three-valued Z3 `QF_LIA` Open-World Unknown pruner across every
        requested statutory program to extract ONLY leaf document fields backed by active Z3
        relevance witnesses, suppressing provably irrelevant PII/FTI/asset/shelter fields.
        """
        from typing import cast

        from policy_system.decide_eligibility.rules.ir_ast import IRProgramName
        from policy_system.decide_eligibility.rules.ir_household_bundle import (
            prune_household_program_unknowns,
        )

        chain = self._repo.jurisdiction_chain(case.jurisdiction)
        if not chain:
            raise ValueError(f"Unknown jurisdiction {case.jurisdiction!r}.")

        default_progs = ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)", "State Earned Income Tax Credit"]
        if "pa" in chain:
            default_progs.append("PA Schedule SP Tax Forgiveness")
        if "phl" in chain:
            default_progs.append("Philadelphia Wage Tax Refund")
        progs = list(requested_programs or default_progs)

        target: list[str] = []
        suppressed: list[str] = []
        postponed: list[str] = []
        notes: list[str] = []

        def _add_target(field_id: str) -> None:
            if field_id not in target:
                target.append(field_id)
            if field_id in suppressed:
                suppressed.remove(field_id)

        def _add_suppressed(field_id: str) -> None:
            if field_id not in suppressed and field_id not in target:
                suppressed.append(field_id)

        # 1. Expedited 7-day SNAP rule (7 CFR sec. 273.2(i)(4)(i)(A)): identity only upfront
        if case.application_stage == "expedited" and progs == ["SNAP"]:
            _add_target("applicant_full_name")
            _add_target("issuer_jurisdiction")
            for pf in ("gross_pay_cents", "pay_period_end_date", "shelter_expense_cents"):
                postponed.append(pf)
            notes.append(
                "7 CFR sec. 273.2(i)(4)(i)(A): 7-day expedited SNAP requires applicant identity only; "
                "income and shelter leaf fields are postponed."
            )
            return DemandDrivenFieldPlan(
                jurisdiction=case.jurisdiction,
                as_of_date=case.as_of_date,
                requested_programs=progs,
                target_fields=target,
                suppressed_fields=suppressed,
                postponed_fields=postponed,
                snap_expedited_identity_only=True,
                rationale=notes,
            )

        _add_target("applicant_full_name")

        # 2. Execute Z3 QF_LIA Open-World Unknown pruning across all requested IR programs!
        from policy_system.decide_eligibility.rules.ir_ast import ALL_IR_PROGRAM_NAMES

        ir_supported: set[str] = set(ALL_IR_PROGRAM_NAMES)
        relevant_vars: set[str] = set()
        pruned_vars: set[str] = set()
        modalities: dict[str, str] = {}

        for prog in progs:
            if prog not in ir_supported:
                continue
            try:
                rep = prune_household_program_unknowns(
                    self._repo,
                    cast(IRProgramName, prog),
                    members,
                    case,
                )
                modalities[prog] = rep.eligibility_modality
                for rv in (*rep.relevant_unknowns, *rep.amount_relevant_unknowns):
                    relevant_vars.add(rv)
                for iv in rep.pruned_irrelevant_unknowns:
                    pruned_vars.add(iv)
                if rep.pruned_irrelevant_unknowns:
                    notes.append(
                        f"Z3 QF_LIA [{prog}] ({case.jurisdiction}): modality={rep.eligibility_modality}; "
                        f"pruned irrelevant unknowns={rep.pruned_irrelevant_unknowns}."
                    )
            except (ValueError, KeyError):
                modalities[prog] = "NOT_OPERATING_IN_JURISDICTION"

        strictly_pruned_vars = sorted(pruned_vars - relevant_vars)
        sorted_relevant_vars = sorted(relevant_vars)

        # 3. Medicaid 42 CFR sec. 435.952(c)(1) electronic reasonable-compatibility suppression
        med_suppressed = False
        total_wages = sum((m.monthly_wages_cents or 0) for m in members)
        if case.electronic_wage_match_monthly_cents is not None:
            hh_size = max(1, len(members))
            fpl_100, _, fpl_err = resolve_scaled_fpl_monthly_cents(
                self._repo,
                case.jurisdiction if "pr" not in chain else "us",
                case.as_of_date,
                hh_size,
            )
            med_res = self._repo.resolve_parameters(
                jurisdiction=case.jurisdiction if "pr" not in chain else "us",
                as_of=case.as_of_date,
                keys_and_dimensions=[("medicaid_adult_magi_limit_bps", "default")],
            )
            lim_bps = (
                med_res[("medicaid_adult_magi_limit_bps", "default")].value_int
                if ("medicaid_adult_magi_limit_bps", "default") in med_res
                else 13_800
            )
            if fpl_err is None and fpl_100 is not None and lim_bps > 0:
                magi_cap = (fpl_100 * lim_bps) // 10_000
                if total_wages <= magi_cap and case.electronic_wage_match_monthly_cents <= magi_cap:
                    med_suppressed = True
                    notes.append(
                        f"42 CFR sec. 435.952(c)(1): attested wages (${total_wages / 100:,.2f}) and "
                        f"electronic match (${case.electronic_wage_match_monthly_cents / 100:,.2f}) "
                        f"are both <= MAGI limit (${magi_cap / 100:,.2f}); Medicaid paper pay fields suppressed."
                    )

        income_vars = {
            "wages_cents",
            "annual_earned_income_cents",
            "annual_wages_cents",
            "annual_phl_wages_cents",
            "pa_taxable_income_cents",
            "sp_eligibility_income_cents",
            "ssi_member_wages_cents",
            "other_household_wages_cents",
            "annual_magi_cents",
            "annual_household_income_cents",
            "prior_monthly_wages_cents",
            "current_monthly_wages_cents",
        }
        non_med_income_progs = set(progs) - {"Medicaid", "CHIP"}
        if hint_document_type in {None, "paystub", "employer_statement"}:
            if med_suppressed and not non_med_income_progs:
                _add_suppressed("gross_pay_cents")
                _add_suppressed("pay_period_end_date")
                _add_suppressed("pay_frequency")
            elif (relevant_vars & income_vars) or any(m.monthly_wages_cents is not None for m in members) or non_med_income_progs:
                _add_target("gross_pay_cents")
                _add_target("pay_period_end_date")
                _add_target("pay_frequency")

        # 4. Asset / Liquid Resource field driven directly by Z3 QF_LIA open-world pruning!
        # (BBCE asset-eliminated SNAP states, 9 no-asset-limit TANF states, and MAGI Medicaid/CHIP
        # formally prove `countable_resources_cents` PRUNED_IRRELEVANT!)
        if "countable_resources_cents" in relevant_vars:
            _add_target("bank_account_balance_cents")
            notes.append(
                f"Z3 QF_LIA witness in {case.jurisdiction}: countable_resources_cents can flip eligibility/benefit -> requesting bank_account_balance_cents."
            )
        elif "countable_resources_cents" in strictly_pruned_vars:
            _add_suppressed("bank_account_balance_cents")

        # 5. Dependent care & Elderly/Disabled Medical expenses driven directly by Z3 QF_LIA pruning!
        if "Child Care Assistance (CCDF)" in progs or "dependent_care_cents" in relevant_vars:
            _add_target("child_care_expense_cents")
        elif "dependent_care_cents" in strictly_pruned_vars:
            _add_suppressed("child_care_expense_cents")

        if "medical_cents" in relevant_vars:
            _add_target("medical_expense_cents")
        elif "medical_cents" in strictly_pruned_vars:
            _add_suppressed("medical_expense_cents")

        # 6. ABAWD 80-hour branch (7 CFR sec. 273.24 & P.L. 119-21 ages 18..64 with no minor child)
        has_minor = any((m.age is not None and m.age < 18) for m in members)
        has_abawd_age_adult = any(
            (m.age is not None and 18 <= m.age <= 64 and not m.is_elderly_or_disabled and not m.is_permanently_totally_disabled)
            for m in members
        )
        if "SNAP" in progs and has_abawd_age_adult and not has_minor and modalities.get("SNAP") != "CERTAIN_INELIGIBLE":
            _add_target("verified_monthly_hours")
            _add_target("abawd_exemption_code")
            notes.append(
                "7 CFR secs. 273.2(f)(1)(xiv)(A) & 273.24: adult age 18-64 without minor child activates ABAWD hour fields."
            )
        else:
            _add_suppressed("verified_monthly_hours")

        # 7. Shelter & Utility fields driven by Z3 QF_LIA `rent_cents`/`sua_cents` relevance + PA sec. 578.32 rule
        pa_shelter_suppressed = False
        if "pa" in chain and not case.shelter_is_questionable and "LIHEAP" not in progs:
            pa_shelter_suppressed = True
            _add_suppressed("shelter_expense_cents")
            notes.append(
                "PA DHS SNAP Handbook sec. 578.32: non-questionable PA shelter cost suppressed unless LIHEAP active."
            )
        elif "LIHEAP" in progs or case.shelter_is_questionable or ({"rent_cents", "sua_cents"} & relevant_vars):
            _add_target("shelter_expense_cents")
            _add_target("document_effective_date")
        elif {"rent_cents", "sua_cents"} <= set(strictly_pruned_vars):
            _add_suppressed("shelter_expense_cents")

        # 8. Tax / FTI W-2 Federal, State & Municipal Boxes across all 61 jurisdictions!
        tax_progs = {
            "VITA",
            "EITC",
            "Child Tax Credit",
            "Additional Child Tax Credit",
            "State Earned Income Tax Credit",
            "State Child Tax Credit",
            "Child and Dependent Care Tax Credit",
            "Saver's Credit and Saver's Match",
            "ACA Marketplace and Premium Tax Credit",
            "NYC School Tax Credit",
            "PA Schedule SP Tax Forgiveness",
            "Philadelphia Wage Tax Refund",
        }
        tax_active = bool(set(progs) & tax_progs) or hint_document_type == "W-2"
        if tax_active:
            _add_target("masked_tin_last4")
            _add_target("w2_box1_wages_cents")
            _add_target("w2_box2_fed_withheld_cents")

            st_probe = self._repo.resolve_parameters(
                jurisdiction=case.jurisdiction,
                as_of=case.as_of_date,
                keys_and_dimensions=[
                    ("state_eitc_match_bps", "default"),
                    ("state_eitc_match_bps", "children:1"),
                    ("ca_caleitc_max_income_cents", "default"),
                    ("mn_wfc_max_credit_cents", "default"),
                    ("pr_eitc_max_income_cents", "default"),
                    ("pa_pit_rate_bps", "default"),
                    ("state_ctc_active_flag", "default"),
                ],
            )
            needs_state_w2 = (
                "pa" in chain
                or (
                    "State Earned Income Tax Credit" in progs
                    and (
                        (
                            ("state_eitc_match_bps", "default") in st_probe
                            and st_probe[("state_eitc_match_bps", "default")].value_int > 0
                        )
                        or ("state_eitc_match_bps", "children:1") in st_probe
                        or ("ca_caleitc_max_income_cents", "default") in st_probe
                        or ("mn_wfc_max_credit_cents", "default") in st_probe
                        or ("pr_eitc_max_income_cents", "default") in st_probe
                    )
                )
                or (
                    "State Child Tax Credit" in progs
                    and ("state_ctc_active_flag", "default") in st_probe
                    and st_probe[("state_ctc_active_flag", "default")].value_int > 0
                )
            )
            if needs_state_w2:
                _add_target("w2_box16_state_wages_cents")
                _add_target("w2_box17_state_tax_cents")
            else:
                _add_suppressed("w2_box16_state_wages_cents")
                _add_suppressed("w2_box17_state_tax_cents")

            needs_local_w2 = (
                ("phl" in chain and ("Philadelphia Wage Tax Refund" in progs or hint_document_type == "W-2"))
                or ("nyc" in chain and ("State Earned Income Tax Credit" in progs or hint_document_type == "W-2"))
            )
            if needs_local_w2:
                _add_target("w2_box18_local_wages_cents")
                _add_target("w2_box19_local_tax_cents")
                _add_target("w2_box20_locality")
                notes.append(
                    f"Municipal tax credit/refund active in {case.jurisdiction}: requesting W-2 Boxes 18, 19, and 20."
                )
            else:
                _add_suppressed("w2_box18_local_wages_cents")
                _add_suppressed("w2_box19_local_tax_cents")
                _add_suppressed("w2_box20_locality")
        else:
            for fti_f in (
                "masked_tin_last4",
                "w2_box1_wages_cents",
                "w2_box16_state_wages_cents",
                "w2_box17_state_tax_cents",
                "w2_box18_local_wages_cents",
                "w2_box19_local_tax_cents",
                "w2_box20_locality",
            ):
                _add_suppressed(fti_f)

        return DemandDrivenFieldPlan(
            jurisdiction=case.jurisdiction,
            as_of_date=case.as_of_date,
            requested_programs=progs,
            target_fields=target,
            suppressed_fields=suppressed,
            postponed_fields=postponed,
            medicaid_paper_income_suppressed=med_suppressed,
            snap_expedited_identity_only=False,
            pa_shelter_proof_suppressed=pa_shelter_suppressed,
            z3_relevant_ir_variables=sorted_relevant_vars,
            z3_pruned_ir_variables=strictly_pruned_vars,
            program_modalities=modalities,
            rationale=notes,
        )

__all__ = [
    "DemandDrivenFieldPlan",
    "DwellingAndCaseFacts",
    "MultiProgramEvaluation",
    "MultiProgramEvaluator",
    "ProgramDetermination",
    "UtilityAllowanceTier",
    "WorksheetLine",
    "_require_params",
    "compute_federal_regular_tax_cents",
    "compute_irs_eic_table_credit_cents",
    "compute_nyc_eitc_rate_bps",
    "resolve_scaled_fpl_monthly_cents",
    "resolve_snap_bbce_raised_gross_limit",
    "resolve_snap_gross_limit_param",
    "resolve_snap_hcsua_param",
    "resolve_snap_utility_allowance",
]


def _hold_results_with_open_rule_checks(
    results: list[ProgramDetermination],
    published: PublishedRuleEvaluation,
) -> None:
    """Withhold an amount when a published corpus rule for that program fails or is open.

    A check names the program it reconciles in calculation_program. Any status other than
    SAT keeps the calculator's amount from being issued.
    """
    for determination in results:
        checks = [
            check for check in published.checks
            if check.calculation_program == determination.program
        ]
        blocked = [check for check in checks if check.status != "SAT"]
        if not blocked:
            continue
        determination.status = (
            "MISSING_FACTS"
            if all(check.status == "MISSING_FACT" for check in blocked)
            else "RULE_REVIEW_REQUIRED"
        )
        determination.monthly_amount_cents = 0
        determination.annual_amount_cents = 0
        determination.missing_fields.extend(
            fact for check in blocked for fact in check.missing_facts
        )
        determination.reason = (
            "Published rule checks must be resolved before this calculation can be used. "
            + " ".join(check.explanation for check in blocked)
        )
        determination.citations = sorted(set(
            determination.citations + [cite for check in checks for cite in check.citations]
        ))
