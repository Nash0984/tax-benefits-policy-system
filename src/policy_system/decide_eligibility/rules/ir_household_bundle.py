from __future__ import annotations

from policy_system.decide_eligibility.rules.ir_ast import (
    evaluate_concrete,
)
from policy_system.decide_eligibility.rules.ir_household_compiler import (
    CompiledHouseholdIRBundle,
    HouseholdIRWageEvaluation,
    compile_household_ir_bundle,
)
from policy_system.decide_eligibility.rules.ir_household_pruning import (
    prune_household_program_unknowns,
)


def evaluate_compiled_ir_bundle_at_wage(
    bundle: CompiledHouseholdIRBundle,
    monthly_wages_cents: int,
) -> HouseholdIRWageEvaluation:
    """
    Evaluates all compiled QF_LIA ProgramRuleSpecs directly via `evaluate_concrete` at
    `monthly_wages_cents` (zero SQL/repo queries, pure integer-cent Rule IR execution).
    """
    w_mo = max(0, monthly_wages_cents)
    snap_w_mo = w_mo + bundle.other_snap_wages_cents
    magi_w_mo = w_mo + bundle.other_magi_wages_cents
    annual_wages = w_mo * 12 + bundle.all_other_wages_annual_cents
    annual_hh_inc = annual_wages + bundle.all_unearned_annual_cents
    annual_earned_tax = w_mo * 12 + bundle.other_filer_annual_earned_cents
    annual_agi_tax = annual_earned_tax + bundle.filer_annual_unearned_cents + bundle.filer_annual_inv_cents
    annual_magi = (magi_w_mo + bundle.magi_unearned_cents) * 12

    prog_states: dict[str, tuple[str, int, list[str]]] = {}
    pres = bundle.program_resources_cents or {}

    def _res_for(pname: str) -> int:
        return pres.get(pname, bundle.resources_cents)

    # 1. SSI & TANF first (for upstream cash & adjunct propagation)
    ssi_yr = 0
    ssi_ok = False
    if "SSI" in bundle.specs:
        ssi_spec, ssi_p = bundle.specs["SSI"]
        ssi_res = evaluate_concrete(
            ssi_spec,
            ssi_p,
            {
                "is_aged_blind_or_disabled": bundle.primary_is_abd,
                "wages_cents": w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "countable_resources_cents": _res_for("SSI"),
            },
        )
        ssi_ok = ssi_res.eligible
        ssi_yr = ssi_res.annual_benefit_cents if ssi_ok else 0
        prog_states["SSI"] = ("ELIGIBLE" if ssi_ok else "INELIGIBLE", ssi_yr, ssi_res.citations)

    tanf_yr = 0
    tanf_mo = 0
    tanf_ok = False
    if "TANF" in bundle.specs:
        t_spec, t_p = bundle.specs["TANF"]
        t_res = evaluate_concrete(
            t_spec,
            t_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "rent_cents": bundle.rent_cents,
                "countable_resources_cents": _res_for("TANF"),
            },
        )
        tanf_ok = t_res.eligible
        tanf_mo = t_res.monthly_benefit_cents if tanf_ok else 0
        tanf_yr = t_res.annual_benefit_cents if tanf_ok else 0
        prog_states["TANF"] = ("ELIGIBLE" if tanf_ok else "INELIGIBLE", tanf_yr, t_res.citations)

    # 2. SNAP or Territory NAP/PAN
    snap_yr = 0
    snap_ok = False
    if "SNAP" in bundle.specs:
        s_spec, s_p = bundle.specs["SNAP"]
        eff_snap_unearned = bundle.snap_unearned_cents + (tanf_mo if bundle.include_tanf_in_snap else 0)
        s_res = evaluate_concrete(
            s_spec,
            s_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": eff_snap_unearned,
                "rent_cents": bundle.rent_cents,
                "sua_cents": bundle.sua_cents,
                "medical_cents": bundle.medical_cents,
                "dependent_care_cents": bundle.dep_care_cents,
                "child_support_cents": bundle.child_support_cents,
                "countable_resources_cents": _res_for("SNAP"),
                "internet_fee_stripped_cents": bundle.internet_fee_cents,
            },
        )
        snap_ok = s_res.eligible
        snap_yr = s_res.annual_benefit_cents if snap_ok else 0
        prog_states["SNAP"] = ("ELIGIBLE" if snap_ok else "INELIGIBLE", snap_yr, s_res.citations)
    elif "Territory Nutrition Assistance (NAP/PAN)" in bundle.specs:
        nap_spec, nap_p = bundle.specs["Territory Nutrition Assistance (NAP/PAN)"]
        nap_res = evaluate_concrete(
            nap_spec,
            nap_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "dependent_care_cents": bundle.dep_care_cents,
                "rent_cents": bundle.rent_cents,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        snap_ok = nap_res.eligible
        snap_yr = nap_res.annual_benefit_cents if snap_ok else 0
        prog_states["Territory Nutrition Assistance (NAP/PAN)"] = (
            "ELIGIBLE" if snap_ok else "INELIGIBLE",
            snap_yr,
            nap_res.citations,
        )

    # 3. Healthcare: Medicaid, CHIP, BHP, ACA APTC, MSP, Part D LIS
    med_ok = False
    if "Medicaid" in bundle.specs:
        m_spec, m_p = bundle.specs["Medicaid"]
        m_res = evaluate_concrete(
            m_spec,
            m_p,
            {
                "wages_cents": magi_w_mo,
                "unearned_cents": bundle.magi_unearned_cents,
                "pretax_deductions_cents": 0,
                "rent_cents": bundle.rent_cents,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        med_ok = m_res.eligible
        prog_states["Medicaid"] = ("ELIGIBLE" if med_ok else "INELIGIBLE", 0, m_res.citations)

    chip_ok = False
    if "CHIP" in bundle.specs:
        c_spec, c_p = bundle.specs["CHIP"]
        c_res = evaluate_concrete(
            c_spec,
            c_p,
            {
                "wages_cents": magi_w_mo,
                "unearned_cents": bundle.magi_unearned_cents,
                "pretax_deductions_cents": 0,
                "rent_cents": bundle.rent_cents,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        chip_ok = c_res.eligible
        prog_states["CHIP"] = ("ELIGIBLE" if chip_ok else "INELIGIBLE", 0, c_res.citations)

    health_sub_yr = 0
    if "Basic Health Program" in bundle.specs:
        bhp_spec, bhp_p = bundle.specs["Basic Health Program"]
        bhp_res = evaluate_concrete(
            bhp_spec,
            bhp_p,
            {
                "wages_cents": magi_w_mo,
                "unearned_cents": bundle.magi_unearned_cents,
                "pretax_deductions_cents": 0,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        bhp_yr = bhp_res.annual_benefit_cents if bhp_res.eligible else 0
        health_sub_yr += bhp_yr
        prog_states["Basic Health Program"] = ("ELIGIBLE" if bhp_res.eligible else "INELIGIBLE", bhp_yr, bhp_res.citations)

    aca_ok = False
    if "ACA Marketplace and Premium Tax Credit" in bundle.specs:
        a_spec, a_p = bundle.specs["ACA Marketplace and Premium Tax Credit"]
        a_res = evaluate_concrete(
            a_spec,
            a_p,
            {"annual_magi_cents": annual_magi, "countable_resources_cents": bundle.resources_cents},
        )
        aca_ok = a_res.eligible
        aca_yr = a_res.annual_benefit_cents if aca_ok else 0
        health_sub_yr += aca_yr
        prog_states["ACA Marketplace and Premium Tax Credit"] = (
            "ELIGIBLE" if aca_ok else "INELIGIBLE",
            aca_yr,
            a_res.citations,
        )

    msp_ok = False
    if "Medicare Savings Programs" in bundle.specs:
        msp_spec, msp_p = bundle.specs["Medicare Savings Programs"]
        msp_res = evaluate_concrete(
            msp_spec,
            msp_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        msp_ok = msp_res.eligible
        msp_yr = msp_res.annual_benefit_cents if msp_ok else 0
        health_sub_yr += msp_yr
        prog_states["Medicare Savings Programs"] = ("ELIGIBLE" if msp_ok else "INELIGIBLE", msp_yr, msp_res.citations)

    if "Part D Low-Income Subsidy" in bundle.specs:
        lis_spec, lis_p = bundle.specs["Part D Low-Income Subsidy"]
        lis_p_dyn = dict(lis_p)
        if med_ok or ssi_ok or msp_ok:
            lis_p_dyn[("lis_deemed_gate", "resolved")] = 1
        lis_res = evaluate_concrete(
            lis_spec,
            lis_p_dyn,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        lis_yr = lis_res.annual_benefit_cents if lis_res.eligible else 0
        health_sub_yr += lis_yr
        prog_states["Part D Low-Income Subsidy"] = (
            "ELIGIBLE" if lis_res.eligible else "INELIGIBLE",
            lis_yr,
            lis_res.citations,
        )

    # 3b. Supplemental Nutrition with SNAP/TANF/Medicaid adjunct propagation: WIC, NSLP, Summer EBT
    supp_nut_yr = 0
    wic_ok = False
    if "WIC" in bundle.specs:
        w_spec, w_p = bundle.specs["WIC"]
        w_res = evaluate_concrete(
            w_spec,
            w_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "adjunct_snap_tanf_medicaid_flag": 1 if (snap_ok or tanf_ok or med_ok) else 0,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        wic_ok = w_res.eligible
        wic_yr = w_res.annual_benefit_cents if wic_ok else 0
        supp_nut_yr += wic_yr
        prog_states["WIC"] = ("ELIGIBLE" if wic_ok else "INELIGIBLE", wic_yr, w_res.citations)

    nslp_ok = False
    if "National School Lunch Program" in bundle.specs:
        n_spec, n_p = bundle.specs["National School Lunch Program"]
        n_res = evaluate_concrete(
            n_spec,
            n_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "direct_cert_snap_tanf_flag": 1 if (snap_ok or tanf_ok) else 0,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        nslp_ok = n_res.eligible
        nslp_yr = n_res.annual_benefit_cents if nslp_ok else 0
        supp_nut_yr += nslp_yr
        prog_states["National School Lunch Program"] = (
            "ELIGIBLE" if nslp_ok else "INELIGIBLE",
            nslp_yr,
            n_res.citations,
        )

    sebt_ok = False
    if "Summer EBT" in bundle.specs:
        sb_spec, sb_p = bundle.specs["Summer EBT"]
        sb_res = evaluate_concrete(
            sb_spec,
            sb_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "streamlined_cert_snap_tanf_flag": 1 if (snap_ok or tanf_ok or med_ok) else 0,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        sebt_ok = sb_res.eligible
        sebt_yr = sb_res.annual_benefit_cents if sebt_ok else 0
        supp_nut_yr += sebt_yr
        prog_states["Summer EBT"] = ("ELIGIBLE" if sebt_ok else "INELIGIBLE", sebt_yr, sb_res.citations)

    # 4. LIHEAP, Lifeline, and Section 8 HCV
    liheap_yr = 0
    liheap_ok = False
    if "LIHEAP" in bundle.specs:
        l_spec, l_p = bundle.specs["LIHEAP"]
        l_res = evaluate_concrete(
            l_spec,
            l_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "rent_cents": bundle.rent_cents,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        liheap_ok = l_res.eligible
        liheap_yr = l_res.annual_benefit_cents if liheap_ok else 0
        prog_states["LIHEAP"] = ("ELIGIBLE" if liheap_ok else "INELIGIBLE", liheap_yr, l_res.citations)

    housing_tel_yr = 0
    sec8_ok = False
    if "Section 8 Housing Choice Voucher" in bundle.specs:
        s8_spec, s8_p = bundle.specs["Section 8 Housing Choice Voucher"]
        s8_res = evaluate_concrete(
            s8_spec,
            s8_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "rent_cents": bundle.rent_cents,
                "dependent_care_cents": bundle.dep_care_cents,
                "countable_resources_cents": _res_for("Section 8 Housing Choice Voucher"),
            },
        )
        sec8_ok = s8_res.eligible
        s8_yr = s8_res.annual_benefit_cents if sec8_ok else 0
        housing_tel_yr += s8_yr
        prog_states["Section 8 Housing Choice Voucher"] = (
            "ELIGIBLE" if sec8_ok else "INELIGIBLE",
            s8_yr,
            s8_res.citations,
        )

    if "Lifeline" in bundle.specs:
        ll_spec, ll_p = bundle.specs["Lifeline"]
        ll_res = evaluate_concrete(
            ll_spec,
            ll_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "adjunct_qualifying_program_flag": 1 if (snap_ok or med_ok or ssi_ok or sec8_ok) else 0,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        ll_yr = ll_res.annual_benefit_cents if ll_res.eligible else 0
        housing_tel_yr += ll_yr
        prog_states["Lifeline"] = ("ELIGIBLE" if ll_res.eligible else "INELIGIBLE", ll_yr, ll_res.citations)

    # 5. CCDF Child Care Assistance & Family Co-Pay
    ccdf_net_yr = 0
    ccdf_copay_yr = 0
    ccdf_ok = False
    if "Child Care Assistance (CCDF)" in bundle.specs:
        cc_spec, cc_p = bundle.specs["Child Care Assistance (CCDF)"]
        cc_res = evaluate_concrete(
            cc_spec,
            cc_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "rent_cents": bundle.rent_cents,
                "countable_resources_cents": bundle.resources_cents,
            },
        )
        ccdf_ok = cc_res.eligible
        ccdf_net_yr = cc_res.annual_benefit_cents if ccdf_ok else 0
        ccdf_copay_yr = cc_res.step_values.get("family_copay_cents", 0) * 12 if ccdf_ok else 0
        prog_states["Child Care Assistance (CCDF)"] = (
            "ELIGIBLE" if ccdf_ok else "INELIGIBLE",
            ccdf_net_yr,
            cc_res.citations,
        )
        if ccdf_ok and cc_p.get(("ccdf_waiver_floor_cents", "resolved"), 0) > 0:
            prog_states["CCDF Co-Pay Poverty Waiver"] = (
                "ELIGIBLE" if ccdf_copay_yr == 0 else "INELIGIBLE",
                0,
                cc_res.citations,
            )

    # 6. Federal EITC, Regular Tax, CTC, ACTC, CDCTC, and Saver's Credit/Match
    fed_eitc_yr = 0
    if "EITC" in bundle.specs:
        e_spec, e_p = bundle.specs["EITC"]
        e_res = evaluate_concrete(
            e_spec,
            e_p,
            {
                "annual_earned_income_cents": annual_earned_tax,
                "annual_agi_cents": annual_agi_tax,
                "annual_investment_income_cents": bundle.filer_annual_inv_cents,
            },
        )
        fed_eitc_yr = e_res.annual_benefit_cents if e_res.eligible else 0
        prog_states["EITC"] = ("ELIGIBLE" if e_res.eligible else "INELIGIBLE", fed_eitc_yr, e_res.citations)

    reg_tax_yr = 0
    ctc_yr = 0
    actc_yr = 0
    if "Child Tax Credit" in bundle.specs:
        ctc_spec, ctc_p = bundle.specs["Child Tax Credit"]
        ctc_res = evaluate_concrete(
            ctc_spec,
            ctc_p,
            {
                "annual_earned_income_cents": annual_earned_tax,
                "annual_agi_cents": annual_agi_tax,
            },
        )
        reg_tax_yr = ctc_res.step_values.get("regular_tax_liability", 0)
        ctc_yr = ctc_res.annual_benefit_cents if ctc_res.eligible else 0
        actc_yr = ctc_res.step_values.get("refundable_actc", 0) if ctc_res.eligible else 0
        prog_states["Child Tax Credit"] = (
            "ELIGIBLE" if ctc_res.eligible else "INELIGIBLE",
            ctc_yr,
            ctc_res.citations,
        )
        prog_states["Additional Child Tax Credit"] = (
            "ELIGIBLE" if actc_yr > 0 else "INELIGIBLE",
            actc_yr,
            ctc_res.citations,
        )
    elif "Additional Child Tax Credit" in bundle.specs:
        actc_spec, actc_p = bundle.specs["Additional Child Tax Credit"]
        actc_res = evaluate_concrete(
            actc_spec,
            actc_p,
            {"annual_earned_income_cents": annual_earned_tax, "annual_agi_cents": annual_agi_tax},
        )
        actc_yr = actc_res.annual_benefit_cents if actc_res.eligible else 0
        prog_states["Additional Child Tax Credit"] = (
            "ELIGIBLE" if actc_yr > 0 else "INELIGIBLE",
            actc_yr,
            actc_res.citations,
        )

    other_fed_cred_yr = 0
    if "Child and Dependent Care Tax Credit" in bundle.specs:
        cd_spec, cd_p = bundle.specs["Child and Dependent Care Tax Credit"]
        cd_res = evaluate_concrete(
            cd_spec,
            cd_p,
            {
                "annual_earned_income_cents": annual_earned_tax,
                "annual_agi_cents": annual_agi_tax,
                "annual_dependent_care_expenses_cents": bundle.dep_care_cents * 12,
            },
        )
        cd_yr = cd_res.annual_benefit_cents if cd_res.eligible else 0
        other_fed_cred_yr += cd_yr
        prog_states["Child and Dependent Care Tax Credit"] = (
            "ELIGIBLE" if cd_res.eligible else "INELIGIBLE",
            cd_yr,
            cd_res.citations,
        )

    if "Saver's Credit and Saver's Match" in bundle.specs:
        sv_spec, sv_p = bundle.specs["Saver's Credit and Saver's Match"]
        sv_res = evaluate_concrete(
            sv_spec,
            sv_p,
            {
                "annual_agi_cents": annual_agi_tax,
                "annual_retirement_contribution_cents": bundle.retirement_contrib_annual_cents,
            },
        )
        sv_yr = sv_res.annual_benefit_cents if sv_res.eligible else 0
        other_fed_cred_yr += sv_yr
        prog_states["Saver's Credit and Saver's Match"] = (
            "ELIGIBLE" if sv_res.eligible else "INELIGIBLE",
            sv_yr,
            sv_res.citations,
        )

    # 7. State & Municipal Earned Income Credits AND State Child Tax Credits
    state_eitc_yr = 0
    if "State Earned Income Tax Credit" in bundle.specs:
        se_spec, se_p = bundle.specs["State Earned Income Tax Credit"]
        se_res = evaluate_concrete(
            se_spec,
            se_p,
            {
                "annual_earned_income_cents": annual_earned_tax,
                "annual_agi_cents": annual_agi_tax,
                "annual_investment_income_cents": bundle.filer_annual_inv_cents,
            },
        )
        state_eitc_yr = se_res.annual_benefit_cents if se_res.eligible else 0
        prog_states["State Earned Income Tax Credit"] = (
            "ELIGIBLE" if se_res.eligible else "INELIGIBLE",
            state_eitc_yr,
            se_res.citations,
        )

    state_pit_yr = 0
    if "State Individual Income Tax" in bundle.specs:
        spit_spec, spit_p = bundle.specs["State Individual Income Tax"]
        spit_res = evaluate_concrete(spit_spec, spit_p, {"annual_agi_cents": annual_agi_tax})
        state_pit_yr = spit_res.annual_benefit_cents if spit_res.eligible else 0
        prog_states["State Individual Income Tax"] = (
            "ELIGIBLE" if spit_res.eligible else "INELIGIBLE",
            state_pit_yr,
            spit_res.citations,
        )

    if "Unemployment Insurance" in bundle.specs:
        ui_spec, ui_p = bundle.specs["Unemployment Insurance"]
        ui_vnames = {v.name for v in ui_spec.variables}
        if "base_period_q1_wages_cents" in ui_vnames:
            ui_env = {
                "base_period_q1_wages_cents": bundle.ui_q1_cents,
                "base_period_q2_wages_cents": bundle.ui_q2_cents,
                "base_period_q3_wages_cents": bundle.ui_q3_cents,
                "base_period_q4_wages_cents": bundle.ui_q4_cents,
                "alternate_base_period_recent_quarter_wages_cents": bundle.ui_abp_cents,
                "current_monthly_wages_cents": w_mo,
            }
        else:
            ui_env = {"prior_monthly_wages_cents": w_mo, "current_monthly_wages_cents": w_mo}
        ui_res = evaluate_concrete(ui_spec, ui_p, ui_env)
        prog_states["Unemployment Insurance"] = (
            "ELIGIBLE" if ui_res.eligible else "INELIGIBLE",
            ui_res.annual_benefit_cents if ui_res.eligible else 0,
            ui_res.citations,
        )

    if "Paid Family and Medical Leave" in bundle.specs:
        pf_spec, pf_p = bundle.specs["Paid Family and Medical Leave"]
        pf_vnames = {v.name for v in pf_spec.variables}
        if "base_period_q1_wages_cents" in pf_vnames:
            pf_env = {
                "base_period_q1_wages_cents": bundle.ui_q1_cents,
                "base_period_q2_wages_cents": bundle.ui_q2_cents,
                "base_period_q3_wages_cents": bundle.ui_q3_cents,
                "base_period_q4_wages_cents": bundle.ui_q4_cents,
                "alternate_base_period_recent_quarter_wages_cents": bundle.ui_abp_cents,
            }
        else:
            pf_env = {"prior_monthly_wages_cents": w_mo}
        pf_res = evaluate_concrete(pf_spec, pf_p, pf_env)
        prog_states["Paid Family and Medical Leave"] = (
            "ELIGIBLE" if pf_res.eligible else "INELIGIBLE",
            pf_res.annual_benefit_cents if pf_res.eligible else 0,
            pf_res.citations,
        )

    state_ctc_yr = 0
    if "State Child Tax Credit" in bundle.specs:
        sctc_spec, sctc_p = bundle.specs["State Child Tax Credit"]
        sctc_res = evaluate_concrete(
            sctc_spec,
            sctc_p,
            {
                "annual_earned_income_cents": annual_earned_tax,
                "annual_agi_cents": annual_agi_tax,
                "annual_investment_income_cents": bundle.filer_annual_inv_cents,
            },
        )
        state_ctc_yr = sctc_res.annual_benefit_cents if sctc_res.eligible else 0
        prog_states["State Child Tax Credit"] = (
            "ELIGIBLE" if sctc_res.eligible else "INELIGIBLE",
            state_ctc_yr,
            sctc_res.citations,
        )

    # 8. State & Municipal Relief: PA, PHL, CHI, COOK, NYC
    pa_net_pit = 0
    if "PA Schedule SP Tax Forgiveness" in bundle.specs:
        sp_spec, sp_p = bundle.specs["PA Schedule SP Tax Forgiveness"]
        pa_taxable = annual_earned_tax + bundle.filer_annual_inv_cents
        sp_elig = pa_taxable + bundle.pa_sp_extra_elig_cents + bundle.pa_sp_unearned_cents
        sp_res = evaluate_concrete(
            sp_spec,
            sp_p,
            {
                "pa_taxable_income_cents": pa_taxable,
                "sp_eligibility_income_cents": sp_elig,
            },
        )
        gross_pit = sp_res.step_values.get("pa_gross_pit", 0)
        sp_credit = sp_res.annual_benefit_cents if sp_res.eligible else 0
        pa_net_pit = max(0, gross_pit - sp_credit)
        prog_states["PA Schedule SP Tax Forgiveness"] = (
            "ELIGIBLE" if sp_res.eligible else "INELIGIBLE",
            sp_credit,
            sp_res.citations,
        )

    pa1000_yr = 0
    if "Pennsylvania Property Tax Rent Rebate Program" in bundle.specs:
        pt_spec, pt_p = bundle.specs["Pennsylvania Property Tax Rent Rebate Program"]
        pt_res = evaluate_concrete(
            pt_spec,
            pt_p,
            {
                "annual_wages_cents": annual_wages,
                "annual_unearned_cents": bundle.all_unearned_annual_cents,
            },
        )
        pa1000_yr = pt_res.annual_benefit_cents if pt_res.eligible else 0
        prog_states["Pennsylvania Property Tax Rent Rebate Program"] = (
            "ELIGIBLE" if pt_res.eligible else "INELIGIBLE",
            pa1000_yr,
            pt_res.citations,
        )

    phl_wt_yr = 0
    if "Philadelphia Wage Tax Refund" in bundle.specs:
        wt_spec, wt_p = bundle.specs["Philadelphia Wage Tax Refund"]
        pa_taxable = annual_earned_tax + bundle.filer_annual_inv_cents
        sp_elig = pa_taxable + bundle.pa_sp_extra_elig_cents + bundle.pa_sp_unearned_cents
        wt_res = evaluate_concrete(
            wt_spec,
            wt_p,
            {
                "annual_phl_wages_cents": annual_wages,
                "sp_eligibility_income_cents": sp_elig,
            },
        )
        phl_wt_yr = wt_res.annual_benefit_cents if wt_res.eligible else 0
        prog_states["Philadelphia Wage Tax Refund"] = (
            "ELIGIBLE" if wt_res.eligible else "INELIGIBLE",
            phl_wt_yr,
            wt_res.citations,
        )

    local_muni_yr = 0
    if "Philadelphia Tiered Assistance Program (TAP)" in bundle.specs:
        tap_spec, tap_p = bundle.specs["Philadelphia Tiered Assistance Program (TAP)"]
        tap_res = evaluate_concrete(
            tap_spec,
            tap_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "monthly_water_bill_cents": bundle.water_bill_cents,
            },
        )
        tap_yr = tap_res.annual_benefit_cents if tap_res.eligible else 0
        local_muni_yr += tap_yr
        prog_states["Philadelphia Tiered Assistance Program (TAP)"] = (
            "ELIGIBLE" if tap_res.eligible else "INELIGIBLE",
            tap_yr,
            tap_res.citations,
        )

    if "Chicago Utility Billing Relief" in bundle.specs:
        ubr_spec, ubr_p = bundle.specs["Chicago Utility Billing Relief"]
        ubr_res = evaluate_concrete(
            ubr_spec,
            ubr_p,
            {
                "wages_cents": snap_w_mo,
                "unearned_cents": bundle.snap_unearned_cents,
                "monthly_water_sewer_bill_cents": bundle.water_bill_cents,
            },
        )
        ubr_yr = ubr_res.annual_benefit_cents if ubr_res.eligible else 0
        local_muni_yr += ubr_yr
        prog_states["Chicago Utility Billing Relief"] = (
            "ELIGIBLE" if ubr_res.eligible else "INELIGIBLE",
            ubr_yr,
            ubr_res.citations,
        )

    if "Cook County Property Tax Relief" in bundle.specs:
        ck_spec, ck_p = bundle.specs["Cook County Property Tax Relief"]
        ck_res = evaluate_concrete(
            ck_spec,
            ck_p,
            {"annual_household_income_cents": annual_hh_inc},
        )
        ck_yr = ck_res.annual_benefit_cents if ck_res.eligible else 0
        local_muni_yr += ck_yr
        prog_states["Cook County Property Tax Relief"] = (
            "ELIGIBLE" if ck_res.eligible else "INELIGIBLE",
            ck_yr,
            ck_res.citations,
        )
        if ck_p.get(("cook_senior_65_gate", "resolved"), 0) == 1:
            frz_sav = ck_res.step_values.get("cook_senior_freeze_savings", 0)
            prog_states["Cook County Senior Freeze ($65,000 Cliff)"] = (
                "ELIGIBLE" if frz_sav > 0 else "INELIGIBLE",
                frz_sav,
                ck_res.citations,
            )

    if "NYC Fair Fares" in bundle.specs:
        ff_spec, ff_p = bundle.specs["NYC Fair Fares"]
        ff_res = evaluate_concrete(
            ff_spec,
            ff_p,
            {"wages_cents": snap_w_mo, "unearned_cents": bundle.snap_unearned_cents},
        )
        ff_yr = ff_res.annual_benefit_cents if ff_res.eligible else 0
        local_muni_yr += ff_yr
        prog_states["NYC Fair Fares"] = ("ELIGIBLE" if ff_res.eligible else "INELIGIBLE", ff_yr, ff_res.citations)

    if "NYC School Tax Credit" in bundle.specs:
        stc_spec, stc_p = bundle.specs["NYC School Tax Credit"]
        stc_res = evaluate_concrete(stc_spec, stc_p, {"annual_agi_cents": annual_agi_tax})
        stc_yr = stc_res.annual_benefit_cents if stc_res.eligible else 0
        local_muni_yr += stc_yr
        prog_states["NYC School Tax Credit"] = (
            "ELIGIBLE" if stc_res.eligible else "INELIGIBLE",
            stc_yr,
            stc_res.citations,
        )

    if "NYC Rent Freeze (SCRIE/DRIE)" in bundle.specs:
        rf_spec, rf_p = bundle.specs["NYC Rent Freeze (SCRIE/DRIE)"]
        rf_res = evaluate_concrete(
            rf_spec,
            rf_p,
            {"annual_household_income_cents": annual_hh_inc, "rent_cents": bundle.rent_cents},
        )
        rf_yr = rf_res.annual_benefit_cents if rf_res.eligible else 0
        local_muni_yr += rf_yr
        prog_states["NYC Rent Freeze (SCRIE/DRIE)"] = (
            "ELIGIBLE" if rf_res.eligible else "INELIGIBLE",
            rf_yr,
            rf_res.citations,
        )

    total_tax_credits = fed_eitc_yr + ctc_yr + actc_yr + state_eitc_yr + state_ctc_yr + other_fed_cred_yr
    pa_phl_relief = pa1000_yr + phl_wt_yr
    # Pennsylvania's tax after Schedule SP forgiveness is pa_net_pit; every other jurisdiction's
    # income tax is its schedule's amount.
    state_income_tax_yr = pa_net_pit if "PA Schedule SP Tax Forgiveness" in bundle.specs else state_pit_yr
    net_resources = (
        annual_wages
        - reg_tax_yr
        - state_income_tax_yr
        + ssi_yr
        + snap_yr
        + supp_nut_yr
        + health_sub_yr
        + housing_tel_yr
        + tanf_yr
        + liheap_yr
        + ccdf_net_yr
        + total_tax_credits
        + pa_phl_relief
        + local_muni_yr
    )

    return HouseholdIRWageEvaluation(
        monthly_wages_cents=w_mo,
        annual_wages_cents=annual_wages,
        annual_snap_cents=snap_yr,
        annual_tanf_cents=tanf_yr,
        annual_ssi_cents=ssi_yr,
        annual_liheap_cents=liheap_yr,
        annual_ccdf_net_subsidy_cents=ccdf_net_yr,
        annual_ccdf_copay_cents=ccdf_copay_yr,
        annual_supplemental_nutrition_cents=supp_nut_yr,
        annual_healthcare_subsidy_cents=health_sub_yr,
        annual_housing_telecom_cents=housing_tel_yr,
        annual_federal_eitc_cents=fed_eitc_yr,
        annual_ctc_cents=ctc_yr,
        annual_actc_cents=actc_yr,
        annual_state_tax_credits_cents=state_eitc_yr,
        annual_state_ctc_cents=state_ctc_yr,
        annual_other_federal_credits_cents=other_fed_cred_yr,
        annual_tax_credits_cents=total_tax_credits,
        annual_pa_phl_relief_cents=pa_phl_relief,
        annual_local_municipal_relief_cents=local_muni_yr,
        federal_regular_tax_cents=reg_tax_yr,
        pa_net_pit_cents=pa_net_pit,
        annual_state_pit_cents=state_pit_yr,
        state_income_tax_cents=state_income_tax_yr,
        annual_net_resources_cents=net_resources,
        medicaid_eligible=med_ok,
        chip_eligible=chip_ok,
        tanf_eligible=tanf_ok,
        liheap_eligible=liheap_ok,
        ccdf_eligible=ccdf_ok,
        aca_aptc_eligible=aca_ok,
        wic_eligible=wic_ok,
        school_meals_eligible=nslp_ok,
        summer_ebt_eligible=sebt_ok,
        program_states=prog_states,
    )


__all__ = [
    "CompiledHouseholdIRBundle",
    "HouseholdIRWageEvaluation",
    "compile_household_ir_bundle",
    "evaluate_compiled_ir_bundle_at_wage",
    "prune_household_program_unknowns",
]
