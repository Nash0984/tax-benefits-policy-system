from __future__ import annotations

from policy_system.decide_eligibility.rules.evaluator_local_tax import EvaluatorLocalTaxMixin
from policy_system.decide_eligibility.rules.evaluator_models import (
    DwellingAndCaseFacts,
    ProgramDetermination,
    WorksheetLine,
)
from policy_system.decide_eligibility.rules.evaluator_params import (
    _require_params,
    compute_federal_regular_tax_cents,
    compute_irs_eic_table_credit_cents,
)
from policy_system.decide_eligibility.rules.household_units import LegalUnitPartition, PersonFact
from policy_system.stored_records.repository import PolicyRepositoryProtocol


class EvaluatorTaxMixin(EvaluatorLocalTaxMixin):
    _repo: PolicyRepositoryProtocol


    def _eval_eitc(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination:
        missing = list(units.irs_missing_facts)
        annual_earned = 0
        annual_unearned = 0
        investment_cents = 0
        filer_ages: list[int] = []
        for pid in units.irs_filer_ids:
            p = by_id[pid]
            if p.age is not None:
                filer_ages.append(p.age)
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                annual_earned += p.monthly_wages_cents * 12 + max(
                    0, p.schedule_c_net_profit_cents or 0
                )
            if p.monthly_unearned_income_cents is not None:
                annual_unearned += p.monthly_unearned_income_cents * 12
            if p.annual_investment_income_cents is not None:
                investment_cents += p.annual_investment_income_cents

        if missing:
            return ProgramDetermination(
                program="EITC",
                status="MISSING_FACTS",
                missing_fields=sorted(set(missing)),
                reason="Missing earned income or dependent facts for EITC.",
            )

        if any(by_id[pid].has_valid_ssn_or_itin_for_tax in {"itin", "none"} for pid in units.irs_filer_ids):
            return ProgramDetermination(
                program="EITC",
                status="INELIGIBLE",
                citations=["26 U.S.C. sec. 32(m)"],
                reason="26 U.S.C. sec. 32(m): federal EITC requires a valid work-authorized Social Security Number for every tax filer.",
            )

        num_kids = min(3, len(units.irs_qualifying_child_ids))
        has_children = num_kids > 0
        kids_key = f"children:{num_kids}"
        filing_dim = "mfj" if units.irs_filing_status == "married_filing_jointly" else "other"
        phaseout_param_key = (
            "eitc_phase_out_start_with_children_cents"
            if has_children
            else "eitc_phase_out_start_no_children_cents"
        )
        completed_dim = f"{filing_dim}:{kids_key}"

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("eitc_max_credit_cents", kids_key),
                ("eitc_phase_in_bps", kids_key),
                ("eitc_phase_out_bps", kids_key),
                (phaseout_param_key, filing_dim),
                ("eitc_completed_phaseout_cents", completed_dim),
                ("eitc_investment_cap_cents", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            return ProgramDetermination(
                program="EITC",
                status="NO_VERIFIED_AUTHORITY",
                reason=err or "Missing EITC parameters.",
            )

        cite = params[("eitc_max_credit_cents", kids_key)].citation
        inv_cap = params[("eitc_investment_cap_cents", "default")].value_int
        if investment_cents > inv_cap or annual_earned <= 0:
            return ProgramDetermination(
                program="EITC",
                status="INELIGIBLE",
                citations=[cite],
                worksheet=[
                    WorksheetLine(
                        step="annual_earned_income",
                        label="Annual Earned Income",
                        amount_cents=annual_earned,
                        citation=cite,
                    ),
                    WorksheetLine(
                        step="investment_income",
                        label="Annual Investment Income",
                        amount_cents=investment_cents,
                        citation=cite,
                    ),
                    WorksheetLine(
                        step="investment_income_limit",
                        label="IRC sec. 32(i) Investment Income Ceiling",
                        amount_cents=inv_cap,
                        citation=cite,
                    ),
                ],
                reason=(
                    "Tax unit has $0 earned income or exceeds the IRC sec. 32(i) investment "
                    "income limit."
                ),
            )

        if not has_children and filer_ages and not any(25 <= a < 65 for a in filer_ages):
            return ProgramDetermination(
                program="EITC",
                status="INELIGIBLE",
                citations=[cite],
                reason=(
                    "Childless EITC under 26 U.S.C. sec. 32(c)(1)(A)(ii)(II) requires at least "
                    "one filer at least age 25 and under age 65."
                ),
            )

        max_credit = params[("eitc_max_credit_cents", kids_key)].value_int
        phase_in_bps = params[("eitc_phase_in_bps", kids_key)].value_int
        phase_out_bps = params[("eitc_phase_out_bps", kids_key)].value_int
        phase_out_start = params[(phaseout_param_key, filing_dim)].value_int
        completed_phaseout = params[("eitc_completed_phaseout_cents", completed_dim)].value_int

        annual_agi = annual_earned + annual_unearned + investment_cents
        earned_credit = compute_irs_eic_table_credit_cents(
            income_cents=annual_earned,
            max_credit_cents=max_credit,
            phase_in_bps=phase_in_bps,
            phase_out_bps=phase_out_bps,
            phase_out_start_cents=phase_out_start,
            completed_phaseout_cents=completed_phaseout,
        )
        if annual_agi > annual_earned and ((annual_agi + 50) // 100) * 100 >= phase_out_start:
            agi_credit = compute_irs_eic_table_credit_cents(
                income_cents=annual_agi,
                max_credit_cents=max_credit,
                phase_in_bps=phase_in_bps,
                phase_out_bps=phase_out_bps,
                phase_out_start_cents=phase_out_start,
                completed_phaseout_cents=completed_phaseout,
            )
            credit = min(earned_credit, agi_credit)
        else:
            credit = earned_credit

        return ProgramDetermination(
            program="EITC",
            status="ELIGIBLE" if credit > 0 else "INELIGIBLE",
            annual_amount_cents=credit,
            monthly_amount_cents=credit // 12,
            citations=[cite],
            worksheet=[
                WorksheetLine(
                    step="annual_earned_income",
                    label="Annual Earned Income",
                    amount_cents=annual_earned,
                    citation=cite,
                ),
                WorksheetLine(
                    step="phase_out_start",
                    label="Applicable EITC Phase-Out Threshold",
                    amount_cents=phase_out_start,
                    citation=cite,
                ),
                WorksheetLine(
                    step="completed_phaseout",
                    label="EITC Completed Phase-Out Ceiling",
                    amount_cents=completed_phaseout,
                    citation=cite,
                ),
                WorksheetLine(
                    step="eitc_credit",
                    label="Federal Earned Income Tax Credit (IRS EIC Table Whole Dollars)",
                    amount_cents=credit,
                    citation=cite,
                ),
            ],
            reason=(
                "Tax unit qualifies for refundable federal EITC under the IRS EIC Table method."
                if credit > 0
                else "Income exceeds the EITC completed phase-out ceiling."
            ),
        )

    def _eval_ctc_and_actc(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        case: DwellingAndCaseFacts,
    ) -> tuple[ProgramDetermination, ProgramDetermination]:
        if case.has_amt_qbi_cap_gains_or_itemized_deductions:
            msg = (
                "Return involves itemized Schedule A, AMT, QBI, or preferential capital-gains "
                "rate schedules outside standard Form 1040 regular-tax scope (ARCH-02 fail-closed)."
            )
            return (
                ProgramDetermination(
                    program="Child Tax Credit",
                    status="OUT_OF_SCOPE",
                    citations=["26 U.S.C. secs. 1(h), 24, 55, 199A"],
                    reason=msg,
                ),
                ProgramDetermination(
                    program="Additional Child Tax Credit",
                    status="OUT_OF_SCOPE",
                    citations=["26 U.S.C. secs. 1(h), 24(d), 55, 199A"],
                    reason=msg,
                ),
            )

        missing = list(units.irs_missing_facts)
        annual_earned = 0
        annual_unearned = 0
        annual_inv = 0
        senior_filers = 0
        for pid in units.irs_filer_ids:
            p = by_id[pid]
            if p.age is not None and p.age >= 65:
                senior_filers += 1
            if p.monthly_wages_cents is None:
                missing.append(f"{pid}.monthly_wages_cents")
            else:
                annual_earned += p.monthly_wages_cents * 12 + max(
                    0, p.schedule_c_net_profit_cents or 0
                )
            if p.monthly_unearned_income_cents is not None:
                annual_unearned += p.monthly_unearned_income_cents * 12
            if p.annual_investment_income_cents is not None:
                annual_inv += p.annual_investment_income_cents

        ctc_qualifying_kids = list(units.ctc_qualifying_child_ids)

        if missing:
            m_sorted = sorted(set(missing))
            return (
                ProgramDetermination(
                    program="Child Tax Credit",
                    status="MISSING_FACTS",
                    missing_fields=m_sorted,
                    reason="Missing facts for Child Tax Credit.",
                ),
                ProgramDetermination(
                    program="Additional Child Tax Credit",
                    status="MISSING_FACTS",
                    missing_fields=m_sorted,
                    reason="Missing facts for Additional Child Tax Credit.",
                ),
            )

        params, err = _require_params(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            [
                ("ctc_max_per_child_cents", "default"),
                ("actc_refundable_cap_cents", "default"),
                ("actc_earned_income_floor_cents", "default"),
                ("actc_phase_in_bps", "default"),
            ],
            case.as_of_recorded,
        )
        if err or params is None:
            msg = err or "Missing Child Tax Credit parameters."
            return (
                ProgramDetermination(
                    program="Child Tax Credit",
                    status="NO_VERIFIED_AUTHORITY",
                    reason=msg,
                ),
                ProgramDetermination(
                    program="Additional Child Tax Credit",
                    status="NO_VERIFIED_AUTHORITY",
                    reason=msg,
                ),
            )

        ctc_cite = params[("ctc_max_per_child_cents", "default")].citation
        actc_cite = params[("actc_refundable_cap_cents", "default")].citation
        num_kids = len(ctc_qualifying_kids)

        if num_kids == 0:
            return (
                ProgramDetermination(
                    program="Child Tax Credit",
                    status="INELIGIBLE",
                    citations=[ctc_cite],
                    reason="No qualifying children under age 17.",
                ),
                ProgramDetermination(
                    program="Additional Child Tax Credit",
                    status="INELIGIBLE",
                    citations=[actc_cite],
                    reason="No qualifying children under age 17.",
                ),
            )

        annual_agi = annual_earned + annual_unearned + annual_inv
        tax_cites = {ctc_cite}
        taxable_income_cents = 0
        if case.federal_income_tax_liability_cents is not None:
            reg_tax_cents = max(0, case.federal_income_tax_liability_cents)
            reg_tax_cite = ctc_cite
        else:
            comp_tax, taxable_income_cents, comp_cite, tax_err = compute_federal_regular_tax_cents(
                repo=self._repo,
                jurisdiction=case.jurisdiction,
                as_of=case.as_of_date,
                filing_status=units.irs_filing_status,
                annual_agi_cents=annual_agi,
                senior_filer_count=senior_filers,
                as_of_recorded=case.as_of_recorded,
            )
            if tax_err or comp_tax is None or comp_cite is None:
                err_msg = tax_err or "Missing federal regular tax bracket parameters."
                return (
                    ProgramDetermination(
                        program="Child Tax Credit",
                        status="NO_VERIFIED_AUTHORITY",
                        reason=err_msg,
                    ),
                    ProgramDetermination(
                        program="Additional Child Tax Credit",
                        status="NO_VERIFIED_AUTHORITY",
                        reason=err_msg,
                    ),
                )
            reg_tax_cents = comp_tax
            reg_tax_cite = comp_cite
            tax_cites.add(comp_cite)

        max_total_ctc = num_kids * params[("ctc_max_per_child_cents", "default")].value_int
        nonrefundable_ctc = min(max_total_ctc, reg_tax_cents)
        unused_ctc = max(0, max_total_ctc - nonrefundable_ctc)

        floor_cents = params[("actc_earned_income_floor_cents", "default")].value_int
        phase_bps = params[("actc_phase_in_bps", "default")].value_int
        per_child_cap = params[("actc_refundable_cap_cents", "default")].value_int

        earned_formula = (max(0, annual_earned - floor_cents) * phase_bps) // 10_000
        actc_amount = min(unused_ctc, num_kids * per_child_cap, earned_formula)

        ctc_ws = [
            WorksheetLine(
                step="federal_taxable_income",
                label="Federal Taxable Income",
                amount_cents=taxable_income_cents,
                citation=reg_tax_cite,
            ),
            WorksheetLine(
                step="regular_tax_liability",
                label="Federal Regular Income Tax Before Credits",
                amount_cents=reg_tax_cents,
                citation=reg_tax_cite,
            ),
            WorksheetLine(
                step="max_ctc",
                label="Maximum Child Tax Credit Potential",
                amount_cents=max_total_ctc,
                citation=ctc_cite,
            ),
            WorksheetLine(
                step="nonrefundable_ctc",
                label="Nonrefundable Child Tax Credit Applied to Tax",
                amount_cents=nonrefundable_ctc,
                citation=ctc_cite,
            ),
        ]

        ctc_det = ProgramDetermination(
            program="Child Tax Credit",
            status="ELIGIBLE" if max_total_ctc > 0 else "INELIGIBLE",
            annual_amount_cents=nonrefundable_ctc,
            monthly_amount_cents=nonrefundable_ctc // 12,
            citations=sorted(tax_cites),
            worksheet=ctc_ws,
            reason="Qualifying children under age 17 eligible under 26 U.S.C. sec. 24(a).",
        )
        actc_det = ProgramDetermination(
            program="Additional Child Tax Credit",
            status="ELIGIBLE" if actc_amount > 0 else "INELIGIBLE",
            annual_amount_cents=actc_amount,
            monthly_amount_cents=actc_amount // 12,
            citations=sorted({actc_cite, reg_tax_cite}),
            worksheet=[
                WorksheetLine(
                    step="unused_ctc",
                    label="Unused Child Tax Credit",
                    amount_cents=unused_ctc,
                    citation=actc_cite,
                ),
                WorksheetLine(
                    step="refundable_actc",
                    label="Refundable Additional Child Tax Credit",
                    amount_cents=actc_amount,
                    citation=actc_cite,
                ),
            ],
            reason=(
                "Refundable portion computed under 26 U.S.C. sec. 24(d)."
                if actc_amount > 0
                else "No refundable Additional Child Tax Credit available."
            ),
        )
        return ctc_det, actc_det

    def _eval_state_eitc(
        self,
        by_id: dict[str, PersonFact],
        units: LegalUnitPartition,
        federal_eitc: ProgramDetermination,
        case: DwellingAndCaseFacts,
    ) -> ProgramDetermination | None:
        from policy_system.decide_eligibility.rules.ir_ast import evaluate_concrete
        from policy_system.decide_eligibility.rules.ir_programs_tax import (
            build_state_tax_credit_rule_ir,
        )

        probe = self._repo.resolve_parameters(
            jurisdiction=case.jurisdiction,
            as_of=case.as_of_date,
            keys_and_dimensions=[
                ("state_eitc_match_bps", "default"),
                ("state_eitc_match_bps", "children:1"),
                ("ca_caleitc_max_income_cents", "default"),
                ("wa_wftc_max_credit_cents", "children:0"),
                ("mn_wfc_max_credit_cents", "default"),
                ("pr_eitc_max_income_cents", "default"),
                ("nyc_eitc_rate_band_bps", "band:under_5000"),
            ],
            as_of_recorded=case.as_of_recorded,
        )
        if ("state_eitc_match_bps", "default") not in probe:
            return None

        has_enacted_state_credit = (
            probe[("state_eitc_match_bps", "default")].value_int > 0
            or ("state_eitc_match_bps", "children:1") in probe
            or ("ca_caleitc_max_income_cents", "default") in probe
            or ("wa_wftc_max_credit_cents", "children:0") in probe
            or ("mn_wfc_max_credit_cents", "default") in probe
            or ("pr_eitc_max_income_cents", "default") in probe
            or ("nyc_eitc_rate_band_bps", "band:under_5000") in probe
        )
        if not has_enacted_state_credit:
            return None

        match_cite = probe[("state_eitc_match_bps", "default")].citation
        if federal_eitc.status == "MISSING_FACTS":
            return ProgramDetermination(
                program="State Earned Income Tax Credit",
                status="MISSING_FACTS",
                missing_fields=federal_eitc.missing_fields,
                citations=[match_cite],
                reason="Awaiting federal EITC earned income and dependent facts.",
            )

        filer_ids = list(units.irs_filer_ids)
        missing_w = [f"{pid}.monthly_wages_cents" for pid in filer_ids if by_id[pid].monthly_wages_cents is None]
        if missing_w or units.irs_missing_facts:
            return ProgramDetermination(
                program="State Earned Income Tax Credit",
                status="MISSING_FACTS",
                missing_fields=sorted(set([*units.irs_missing_facts, *missing_w])),
                citations=[match_cite],
                reason="Missing earned income or dependent facts for state/local EITC.",
            )

        annual_earned = sum(
            (by_id[pid].monthly_wages_cents or 0) * 12 + max(0, by_id[pid].schedule_c_net_profit_cents or 0)
            for pid in filer_ids
        )
        annual_unearned = sum((by_id[pid].monthly_unearned_income_cents or 0) * 12 for pid in filer_ids)
        annual_inv = sum((by_id[pid].annual_investment_income_cents or 0) for pid in filer_ids)
        annual_agi = annual_earned + annual_unearned + annual_inv
        filer_ages = [a for pid in filer_ids if (a := by_id[pid].age) is not None]
        age_ok = any(25 <= a < 65 for a in filer_ages) if filer_ages else True
        has_u3 = any((_a := by_id[cid].age) is not None and _a < 3 for cid in units.irs_qualifying_child_ids)
        has_u6 = any((_a := by_id[cid].age) is not None and _a < 6 for cid in units.irs_qualifying_child_ids)

        spec, pvals = build_state_tax_credit_rule_ir(
            self._repo,
            case.jurisdiction,
            case.as_of_date,
            filing_status=units.irs_filing_status,
            num_qualifying_children=len(units.irs_qualifying_child_ids),
            has_child_under_3=has_u3,
            has_child_under_6=has_u6,
            filer_meets_childless_age_25_to_64=age_ok,
            state_tax_liability_override_cents=case.state_income_tax_liability_override_cents,
            as_of_recorded=case.as_of_recorded,
        )
        ir_res = evaluate_concrete(
            spec,
            pvals,
            {
                "annual_earned_income_cents": annual_earned,
                "annual_agi_cents": annual_agi,
                "annual_investment_income_cents": annual_inv,
            },
        )
        amt = ir_res.annual_benefit_cents
        ws_tail = [w for w in ir_res.worksheet if w.step in {"nys_eitc_before_household_credit", "nys_household_credit", "nys_eitc", "nyc_eitc", "ca_caleitc_credit", "ca_yctc_credit", "estimated_state_income_tax", "state_eitc"}]
        return ProgramDetermination(
            program="State Earned Income Tax Credit",
            status="ELIGIBLE" if amt > 0 else "INELIGIBLE",
            annual_amount_cents=amt,
            monthly_amount_cents=amt // 12,
            citations=ir_res.citations,
            worksheet=ws_tail,
            reason=(
                "Calculated directly via compiled QF_LIA State/Municipal Earned Income Credit Rule IR."
                if amt > 0
                else "No state or local EITC payable at current income/liability."
            ),
        )

