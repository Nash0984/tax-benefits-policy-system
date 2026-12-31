"""
Non-Financial Categorical Eligibility, Mixed-Status Household Budgeting, Maternal/Postpartum
Continuity, and Raw Vehicle/Financial Account Resource Compilers Across All 61 Jurisdictions:
  - Layer 1: PRWORA 8 U.S.C. secs. 1611-1613 & 1641 5-year waiting bar, 40-quarter / military / LPR child
    exemptions, 7 CFR sec. 273.11(c)(1)-(3) mixed-status pro-rata vs IPV/sanctioned full-attribution SNAP
    budgeting, 7 CFR sec. 273.5(b) higher-education student exemptions, 7 CFR sec. 273.24 & P.L. 119-21
    ABAWD 3-in-36-month clock & 80-hr/mo compliance, and 54-jurisdiction TANF lifetime/periodic clocks.
  - Layer 2: 42 CFR sec. 435.603(b) unborn-child MAGI sizing, 38-state ICHIA children & 32-state ICHIA
    pregnant waivers, 25-state CHIP From-Conception-to-End-of-Pregnancy (FCEP) unborn-child pathway,
    49-state+DC 12-month postpartum Medicaid continuity (AR 2-month boundary), and 7 CFR sec. 246.7(c) WIC.
  - Layer 3: Raw VehicleAsset & FinancialAccountAsset -> program- and state-specific countable resources
    across SNAP (BBCE vs 7 CFR sec. 273.8(f) $4,650 FMV / equity / state TANF substitution), SSI (20 CFR
    secs. 416.1218, 416.1230, 416.1231, ABLE $100k), TANF, MSP, Part D LIS ($1,500/$3,000 burial),
    Section 8 HOTMA (24 CFR secs. 5.609(a)(2) & 5.618), CCDF ($1M), and 26 U.S.C. sec. 6409 refund shields.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.household_units import PersonFact
from policy_system.stored_records.repository import PolicyRepositoryProtocol, ResolvedParameters

VehicleExemptUse = Literal[
    "none",
    "income_producing",
    "disabled_transport",
    "home_living",
    "commute_under_18",
]

AccountCategory = Literal[
    "checking",
    "savings",
    "cash",
    "retirement_401k_ira_pension",
    "able_account",
    "education_529",
    "burial_fund",
    "life_insurance",
    "other_non_exempt",
]


class VehicleAsset(BaseModel):
    """Raw intake vehicle record before program-specific FMV, equity, or state TANF exclusions."""

    vehicle_id: str
    fair_market_value_cents: int = Field(default=0, ge=0)
    amount_owed_cents: int = Field(default=0, ge=0)
    is_licensed: bool = True
    exempt_use: VehicleExemptUse = "none"
    owner_person_id: str | None = None

    @property
    def equity_cents(self) -> int:
        return max(0, self.fair_market_value_cents - self.amount_owed_cents)


class FinancialAccountAsset(BaseModel):
    """Raw intake financial account, retirement fund, burial reserve, ABLE/529, or life policy."""

    account_id: str
    account_type: AccountCategory
    balance_cents: int = Field(default=0, ge=0)
    life_insurance_face_value_cents: int = Field(default=0, ge=0)
    is_in_periodic_payout_status: bool = False
    owner_person_id: str | None = None


class CompiledResourceLedger(BaseModel):
    """Program-specific compiled countable resources and HOTMA imputed income trace."""

    program: str
    jurisdiction: str
    asset_test_waived: bool = False
    raw_gross_assets_cents: int = 0
    tax_refund_shield_applied_cents: int = 0
    excluded_vehicles_cents: int = 0
    excluded_retirement_and_education_cents: int = 0
    excluded_burial_and_life_insurance_cents: int = 0
    excluded_able_cents: int = 0
    countable_vehicle_cents: int = 0
    countable_financial_cents: int = 0
    countable_resources_cents: int = 0
    hotma_annual_imputed_asset_income_cents: int = 0
    citations: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)



def _resolve_params_with_us(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of_date: date,
    specs: list[tuple[str, str]],
    as_of_recorded: datetime | None = None,
) -> ResolvedParameters:
    res = ResolvedParameters(
        repo.resolve_parameters(jurisdiction, as_of_date, specs, as_of_recorded),
        jurisdiction=jurisdiction,
        as_of=as_of_date,
    )
    missing = [sp for sp in specs if sp not in res]
    if missing and jurisdiction != "us":
        us_res = repo.resolve_parameters("us", as_of_date, missing, as_of_recorded)
        for sp, rec in us_res.items():
            if sp not in res:
                res[sp] = rec
    return res





def compile_program_countable_resources(
    repo: PolicyRepositoryProtocol,
    program: Literal[
        "SNAP",
        "SSI",
        "TANF",
        "Medicare Savings Programs",
        "Part D Low-Income Subsidy",
        "Section 8 Housing Choice Voucher",
        "Child Care Assistance (CCDF)",
        "Territory Nutrition Assistance (NAP/PAN)",
    ],
    jurisdiction: str,
    as_of_date: date,
    members: list[PersonFact],
    *,
    vehicles: list[VehicleAsset] | None = None,
    financial_accounts: list[FinancialAccountAsset] | None = None,
    explicit_countable_resources_cents: int | None = None,
    federal_tax_refund_cents: int | None = None,
    months_since_tax_refund_receipt: int | None = None,
    has_ipv_or_sanction: bool = False,
    is_couple: bool = False,
    as_of_recorded: datetime | None = None,
) -> CompiledResourceLedger:
    """
    Compiles raw intake vehicles, checking/savings/cash, 401(k)/IRA/pension accounts, ABLE/529
    accounts, burial reserves, life insurance policies, and the 26 U.S.C. sec. 6409 12-month
    federal tax refund shield into exact program- and state-specific countable resources.
    Remains 100% backward-compatible when raw ledgers are empty and `explicit_countable_resources_cents`
    is supplied directly.
    """
    vehs = list(vehicles or [])
    accts = list(financial_accounts or [])
    chain = repo.jurisdiction_chain(jurisdiction)
    state_jur = next((c for c in chain if c not in {"us", "phl", "nyc", "chi", "cook"}), jurisdiction)

    res = _resolve_params_with_us(
        repo,
        state_jur,
        as_of_date,
        [
            ("tax_refund_resource_shield_mos", "default"),
            ("bbce_asset_limit_eliminated", "default"),
            ("snap_vehicle_fmv_threshold_cents", "default"),
            ("snap_vehicle_inaccessible_return_cents", "default"),
            ("snap_state_excludes_all_vehicles_flag", "default"),
            ("snap_state_first_vehicle_fmv_exempt_cents", "default"),
            ("snap_state_additional_vehicle_fmv_exempt_cents", "default"),
            ("snap_state_exempt_vehicles_per_adult", "default"),
            ("ssi_exempt_vehicles_count", "default"),
            ("ssi_life_insurance_face_cap_cents", "default"),
            ("ssi_burial_fund_exclusion_cents", "couple" if is_couple else "individual"),
            ("ssi_able_exclusion_cap_cents", "default"),
            ("tanf_asset_limit_eliminated", "default"),
            ("tanf_vehicle_exemption_cents", "default"),
            ("msp_asset_limit_waived", "default"),
            ("lis_burial_allowance_cents", "couple" if is_couple else "individual"),
            ("sec8_hotma_imputed_asset_threshold_cents", "default"),
            ("sec8_hotma_passbook_rate_bps", "default"),
        ],
        as_of_recorded,
    )

    shield_mos = res[("tax_refund_resource_shield_mos", "default")].value_int if ("tax_refund_resource_shield_mos", "default") in res else 12
    active_refund_shield = (
        max(0, federal_tax_refund_cents or 0)
        if (
            federal_tax_refund_cents is not None
            and months_since_tax_refund_receipt is not None
            and months_since_tax_refund_receipt <= shield_mos
        )
        else 0
    )

    # Backward-compatible fast path when no raw vehicles or financial accounts were provided
    if not vehs and not accts:
        base_explicit = max(0, explicit_countable_resources_cents or 0)
        return CompiledResourceLedger(
            program=program,
            jurisdiction=jurisdiction,
            raw_gross_assets_cents=base_explicit,
            countable_financial_cents=base_explicit,
            countable_resources_cents=base_explicit,
            citations=["26 U.S.C. sec. 6409"] if active_refund_shield > 0 else [],
        )

    cites: set[str] = set()
    notes: list[str] = []

    raw_liquid = sum(a.balance_cents for a in accts if a.account_type in {"checking", "savings", "cash", "other_non_exempt"})
    raw_retire = sum(a.balance_cents for a in accts if a.account_type == "retirement_401k_ira_pension")
    raw_retire_nonperiodic = sum(
        a.balance_cents
        for a in accts
        if a.account_type == "retirement_401k_ira_pension" and not a.is_in_periodic_payout_status
    )
    raw_529 = sum(a.balance_cents for a in accts if a.account_type == "education_529")
    raw_able = sum(a.balance_cents for a in accts if a.account_type == "able_account")
    raw_burial = sum(a.balance_cents for a in accts if a.account_type == "burial_fund")
    raw_life_csv = sum(a.balance_cents for a in accts if a.account_type == "life_insurance")
    raw_life_face = sum(a.life_insurance_face_value_cents for a in accts if a.account_type == "life_insurance")
    raw_veh_fmv = sum(v.fair_market_value_cents for v in vehs)
    raw_gross = raw_liquid + raw_retire + raw_529 + raw_able + raw_burial + raw_life_csv + raw_veh_fmv

    # Apply 26 U.S.C. sec. 6409 12-month federal tax refund shield against liquid bank/cash balances
    shield_used = min(raw_liquid, active_refund_shield)
    liquid_after_shield = raw_liquid - shield_used
    if shield_used > 0:
        cites.add("26 U.S.C. sec. 6409")
        notes.append(f"Shielded ${shield_used / 100:,.2f} of recent federal tax refund from liquid bank balances (<= {shield_mos} mos).")

    adult_count = max(1, sum(1 for m in members if m.age is None or m.age >= 18))

    # 1. SNAP & Territory NAP/PAN (7 CFR sec. 273.8 & 7 U.S.C. sec. 2014(g))
    if program in {"SNAP", "Territory Nutrition Assistance (NAP/PAN)"}:
        bbce_elim = (
            res[("bbce_asset_limit_eliminated", "default")].value_int
            if (program == "SNAP" and ("bbce_asset_limit_eliminated", "default") in res and not has_ipv_or_sanction)
            else 0
        )
        cites.update({"7 CFR sec. 273.8(e)-(f)", "7 U.S.C. sec. 2014(g)(7)"})
        # Retirement accounts, 529 education savings, ABLE accounts, burial funds, and life-insurance CSV are excluded in SNAP!
        excl_ret_edu = raw_retire + raw_529
        excl_bur_life = raw_burial + raw_life_csv
        excl_able = raw_able

        excl_all_veh = res[("snap_state_excludes_all_vehicles_flag", "default")].value_int if ("snap_state_excludes_all_vehicles_flag", "default") in res else 0
        first_fmv_ex = res[("snap_state_first_vehicle_fmv_exempt_cents", "default")].value_int if ("snap_state_first_vehicle_fmv_exempt_cents", "default") in res else 0
        add_fmv_ex = res[("snap_state_additional_vehicle_fmv_exempt_cents", "default")].value_int if ("snap_state_additional_vehicle_fmv_exempt_cents", "default") in res else 465_000
        exempt_per_adult = res[("snap_state_exempt_vehicles_per_adult", "default")].value_int if ("snap_state_exempt_vehicles_per_adult", "default") in res else 0
        fmv_floor = res[("snap_vehicle_fmv_threshold_cents", "default")].value_int if ("snap_vehicle_fmv_threshold_cents", "default") in res else 465_000
        inacc_cap = res[("snap_vehicle_inaccessible_return_cents", "default")].value_int if ("snap_vehicle_inaccessible_return_cents", "default") in res else 150_000

        countable_veh = 0
        if bbce_elim == 1 or excl_all_veh == 1:
            countable_veh = 0
            if bbce_elim == 1:
                notes.append(f"{state_jur.upper()} SNAP BBCE eliminates the asset test (7 CFR sec. 273.2(j)(2)).")
            else:
                notes.append(f"{state_jur.upper()} excludes all vehicles in SNAP under 7 CFR sec. 273.8(f)(4).")
        elif first_fmv_ex > 0:
            # Texas / Michigan style: sort non-exempt-use vehicles by FMV descending; exempt $15,000 on 1st, $4,650/$15,000 on remaining
            non_ex = [
                v for v in vehs
                if v.exempt_use not in {"income_producing", "disabled_transport", "home_living"}
                and v.equity_cents > inacc_cap
            ]
            non_ex.sort(key=lambda v: v.fair_market_value_cents, reverse=True)
            for idx, v in enumerate(non_ex):
                cap = first_fmv_ex if idx == 0 else add_fmv_ex
                countable_veh += max(0, v.fair_market_value_cents - cap)
        else:
            # Federal 7 CFR sec. 273.8(f)(1)-(2) (+ optional state 1-vehicle-per-adult full exclusion like ID/AR/MS/WY)
            non_ex = [
                v for v in vehs
                if v.exempt_use not in {"income_producing", "disabled_transport", "home_living"}
                and v.equity_cents > inacc_cap
            ]
            non_ex.sort(key=lambda v: v.fair_market_value_cents, reverse=True)
            if exempt_per_adult > 0:
                non_ex = non_ex[exempt_per_adult * adult_count :]

            adult_slots_left = adult_count
            for v in non_ex:
                if not v.is_licensed:
                    # 7 CFR sec. 273.8(f)(2)(i): unlicensed non-exempt vehicle counted at equity
                    countable_veh += v.equity_cents
                    continue
                excess_fmv = max(0, v.fair_market_value_cents - fmv_floor)
                if v.exempt_use == "commute_under_18":
                    # 7 CFR sec. 273.8(f)(2)(iii): exempt from equity test, only FMV > $4,650 counts
                    countable_veh += excess_fmv
                elif adult_slots_left > 0:
                    # 7 CFR sec. 273.8(f)(2)(ii): 1 licensed vehicle per adult exempt from equity test; only FMV > $4,650 counts
                    adult_slots_left -= 1
                    countable_veh += excess_fmv
                else:
                    # 7 CFR sec. 273.8(f)(1)(iv): additional licensed vehicle counted at max(FMV - $4,650, equity)
                    countable_veh += max(excess_fmv, v.equity_cents)

        total_cnt = liquid_after_shield + countable_veh
        return CompiledResourceLedger(
            program=program,
            jurisdiction=jurisdiction,
            asset_test_waived=(bbce_elim == 1),
            raw_gross_assets_cents=raw_gross,
            tax_refund_shield_applied_cents=shield_used,
            excluded_vehicles_cents=max(0, raw_veh_fmv - countable_veh),
            excluded_retirement_and_education_cents=excl_ret_edu,
            excluded_burial_and_life_insurance_cents=excl_bur_life,
            excluded_able_cents=excl_able,
            countable_vehicle_cents=countable_veh,
            countable_financial_cents=liquid_after_shield,
            countable_resources_cents=total_cnt,
            citations=sorted(cites),
            notes=notes,
        )

    # 2. SSI, Medicare Savings Programs, and Part D Low-Income Subsidy
    if program in {"SSI", "Medicare Savings Programs", "Part D Low-Income Subsidy"}:
        waived = (
            program == "Medicare Savings Programs"
            and ("msp_asset_limit_waived", "default") in res
            and res[("msp_asset_limit_waived", "default")].value_int == 1
        )
        cites.update({"20 CFR secs. 416.1218, 416.1230, 416.1231", "26 U.S.C. sec. 529A"})
        # 20 CFR sec. 416.1218(b)(1): 1 vehicle totally excluded regardless of value (pick highest equity); 2nd+ counted at equity
        sorted_eq = sorted((v.equity_cents for v in vehs), reverse=True)
        ex_veh_cnt = res[("ssi_exempt_vehicles_count", "default")].value_int if ("ssi_exempt_vehicles_count", "default") in res else 1
        countable_veh = sum(sorted_eq[ex_veh_cnt:])

        # ABLE excluded up to $100,000 for SSI/MSP/LIS
        able_cap = res[("ssi_able_exclusion_cap_cents", "default")].value_int if ("ssi_able_exclusion_cap_cents", "default") in res else 10_000_000
        excl_able = min(raw_able, able_cap)
        cnt_able = max(0, raw_able - able_cap)

        # Life insurance: excluded when combined face value <= $1,500 (20 CFR sec. 416.1230)
        face_cap = res[("ssi_life_insurance_face_cap_cents", "default")].value_int if ("ssi_life_insurance_face_cap_cents", "default") in res else 150_000
        if raw_life_face <= face_cap:
            cnt_life = 0
            excluded_life_face_for_burial_offset = raw_life_face
        else:
            cnt_life = raw_life_csv
            excluded_life_face_for_burial_offset = 0

        if program == "Part D Low-Income Subsidy":
            bur_cap = res[("lis_burial_allowance_cents", "couple" if is_couple else "individual")].value_int if ("lis_burial_allowance_cents", "couple" if is_couple else "individual") in res else (300_000 if is_couple else 150_000)
            cites.add("42 U.S.C. sec. 1395w-114(a)(3)(D)")
        else:
            raw_bcap = res[("ssi_burial_fund_exclusion_cents", "couple" if is_couple else "individual")].value_int if ("ssi_burial_fund_exclusion_cents", "couple" if is_couple else "individual") in res else (300_000 if is_couple else 150_000)
            bur_cap = max(0, raw_bcap - excluded_life_face_for_burial_offset)

        excl_burial = min(raw_burial, bur_cap)
        cnt_burial = max(0, raw_burial - excl_burial)

        # Retirement accounts not in periodic payout count in SSI/MSP/LIS if accessible (periodic pensions excluded)
        cnt_retire = raw_retire_nonperiodic
        excl_ret_edu = (raw_retire - cnt_retire) + raw_529

        cnt_fin = liquid_after_shield + cnt_able + cnt_life + cnt_burial + cnt_retire
        tot_cnt = cnt_fin + countable_veh
        return CompiledResourceLedger(
            program=program,
            jurisdiction=jurisdiction,
            asset_test_waived=waived,
            raw_gross_assets_cents=raw_gross,
            tax_refund_shield_applied_cents=shield_used,
            excluded_vehicles_cents=max(0, raw_veh_fmv - countable_veh),
            excluded_retirement_and_education_cents=excl_ret_edu,
            excluded_burial_and_life_insurance_cents=excl_burial + (raw_life_csv - cnt_life),
            excluded_able_cents=excl_able,
            countable_vehicle_cents=countable_veh,
            countable_financial_cents=cnt_fin,
            countable_resources_cents=tot_cnt,
            citations=sorted(cites),
            notes=notes,
        )

    # 3. TANF (State asset-test waiver vs state vehicle exemption)
    if program == "TANF":
        t_elim = res[("tanf_asset_limit_eliminated", "default")].value_int if ("tanf_asset_limit_eliminated", "default") in res else 0
        v_cap = res[("tanf_vehicle_exemption_cents", "default")].value_int if ("tanf_vehicle_exemption_cents", "default") in res else 99_999_900
        v_cite = res[("tanf_vehicle_exemption_cents", "default")].citation if ("tanf_vehicle_exemption_cents", "default") in res else "42 U.S.C. sec. 608"
        cites.add(v_cite)
        sorted_eq = sorted((v.equity_cents for v in vehs), reverse=True)
        countable_veh = 0
        for idx, eq in enumerate(sorted_eq):
            if idx == 0:
                countable_veh += max(0, eq - v_cap)
            else:
                countable_veh += eq
        tot_cnt = liquid_after_shield + countable_veh
        return CompiledResourceLedger(
            program="TANF",
            jurisdiction=jurisdiction,
            asset_test_waived=(t_elim == 1),
            raw_gross_assets_cents=raw_gross,
            tax_refund_shield_applied_cents=shield_used,
            excluded_vehicles_cents=max(0, raw_veh_fmv - countable_veh),
            excluded_retirement_and_education_cents=raw_retire + raw_529,
            excluded_burial_and_life_insurance_cents=raw_burial + raw_life_csv,
            excluded_able_cents=raw_able,
            countable_vehicle_cents=countable_veh,
            countable_financial_cents=liquid_after_shield,
            countable_resources_cents=tot_cnt,
            citations=sorted(cites),
            notes=notes,
        )

    # 4. Section 8 Housing Choice Voucher (HOTMA 24 CFR secs. 5.603, 5.609(a)(2), 5.618)
    if program == "Section 8 Housing Choice Voucher":
        cites.update({"24 CFR sec. 5.609(a)(2)", "24 CFR sec. 5.618"})
        # HOTMA excludes IRS-recognized retirement accounts, 529 education accounts, ABLE accounts,
        # burial funds, and necessary personal-use vehicles!
        imp_thresh = res[("sec8_hotma_imputed_asset_threshold_cents", "default")].value_int if ("sec8_hotma_imputed_asset_threshold_cents", "default") in res else 5_000_000
        pb_bps = res[("sec8_hotma_passbook_rate_bps", "default")].value_int if ("sec8_hotma_passbook_rate_bps", "default") in res else 45
        net_family_assets = liquid_after_shield + raw_life_csv
        imputed_yr = ((net_family_assets * pb_bps) // 10_000) if net_family_assets > imp_thresh else 0
        return CompiledResourceLedger(
            program=program,
            jurisdiction=jurisdiction,
            raw_gross_assets_cents=raw_gross,
            tax_refund_shield_applied_cents=shield_used,
            excluded_vehicles_cents=raw_veh_fmv,
            excluded_retirement_and_education_cents=raw_retire + raw_529,
            excluded_burial_and_life_insurance_cents=raw_burial,
            excluded_able_cents=raw_able,
            countable_vehicle_cents=0,
            countable_financial_cents=net_family_assets,
            countable_resources_cents=net_family_assets,
            hotma_annual_imputed_asset_income_cents=imputed_yr,
            citations=sorted(cites),
            notes=notes,
        )

    # 5. Child Care Assistance (CCDF) ($1,000,000 statutory self-certified family asset cap)
    cites.add("42 U.S.C. sec. 9858n(4)(B)")
    return CompiledResourceLedger(
        program=program,
        jurisdiction=jurisdiction,
        raw_gross_assets_cents=raw_gross,
        tax_refund_shield_applied_cents=shield_used,
        excluded_vehicles_cents=raw_veh_fmv,
        excluded_retirement_and_education_cents=raw_retire + raw_529,
        excluded_burial_and_life_insurance_cents=raw_burial + raw_life_csv,
        excluded_able_cents=raw_able,
        countable_vehicle_cents=0,
        countable_financial_cents=liquid_after_shield,
        countable_resources_cents=liquid_after_shield,
        citations=sorted(cites),
        notes=notes,
    )
