from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from policy_system.decide_eligibility.rules.evaluator_models import (
    DwellingAndCaseFacts,
    UtilityAllowanceTier,
)
from policy_system.decide_eligibility.rules.household_units import FilingStatus
from policy_system.stored_records.repository import ParameterRecord, PolicyRepositoryProtocol


def _require_params(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    specs: list[tuple[str, str]],
    as_of_recorded: datetime | None = None,
) -> tuple[dict[tuple[str, str], ParameterRecord] | None, str | None]:
    resolved = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=specs,
        as_of_recorded=as_of_recorded,
    )
    missing_keys = [f"{k} ({d})" for k, d in specs if (k, d) not in resolved]
    if missing_keys:
        return (
            None,
            f"No verified parameters in repository for '{jurisdiction}' on {as_of}: "
            f"{', '.join(missing_keys)}",
        )
    return resolved, None


def resolve_scaled_fpl_monthly_cents(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    hh_size: int,
    as_of_recorded: datetime | None = None,
    calendar_kind: Literal["snap_fy", "hhs_annual"] | None = None,
) -> tuple[int | None, str | None, str | None]:
    """Resolves 100% monthly FPL for sizes 1..8 directly and 9+ via each_additional."""
    eff_size = max(1, hh_size)
    if eff_size <= 8:
        if calendar_kind is not None:
            pref_dim = f"{calendar_kind}:hh_size:{eff_size}"
            pref = repo.resolve_parameters(jurisdiction, as_of, [("fpl_100_monthly_cents", pref_dim)], as_of_recorded)
            if ("fpl_100_monthly_cents", pref_dim) in pref:
                prec = pref[("fpl_100_monthly_cents", pref_dim)]
                return prec.value_int, prec.citation, None
        dim = f"hh_size:{eff_size}"
        params, err = _require_params(
            repo,
            jurisdiction,
            as_of,
            [("fpl_100_monthly_cents", dim)],
            as_of_recorded,
        )
        if err or params is None:
            return None, None, err
        rec = params[("fpl_100_monthly_cents", dim)]
        return rec.value_int, rec.citation, None

    params, err = _require_params(
        repo,
        jurisdiction,
        as_of,
        [
            ("fpl_100_monthly_cents", "hh_size:8"),
            ("fpl_100_monthly_cents", "each_additional"),
        ],
        as_of_recorded,
    )
    if err or params is None:
        return None, None, err
    base8 = params[("fpl_100_monthly_cents", "hh_size:8")]
    incr = params[("fpl_100_monthly_cents", "each_additional")]
    total = base8.value_int + (eff_size - 8) * incr.value_int
    return total, base8.citation, None


def resolve_snap_hcsua_param(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    hh_size: int,
    as_of_recorded: datetime | None = None,
    snap_sua_region: str | None = None,
) -> tuple[ParameterRecord | None, str | None]:
    """
    Resolves sub-state regional SUA (e.g. AK 6 regions, NY Nassau/Suffolk), exact household-size
    SUA (e.g. AZ, NC, TN 1..10, VA, HI 1..10, GU 1..13), or jurisdiction default HCSUA.
    """
    eff_sz = max(1, hh_size)
    exact_dim = f"hh_size:{min(13, eff_sz)}"
    cap10_dim = f"hh_size:{min(10, eff_sz)}"
    cap6_dim = f"hh_size:{min(6, eff_sz)}"
    query_pairs: list[tuple[str, str]] = []
    if snap_sua_region:
        query_pairs.append(("hcsua_cents", f"region:{snap_sua_region.strip().lower()}"))
    query_pairs.extend(
        [
            ("hcsua_cents", exact_dim),
            ("hcsua_cents", cap10_dim),
            ("hcsua_cents", cap6_dim),
            ("hcsua_cents", "default"),
            ("sua_electricity_cents", exact_dim),
            ("sua_electricity_cents", cap10_dim),
            ("sua_electricity_cents", "default"),
        ]
    )
    resolved = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=query_pairs,
        as_of_recorded=as_of_recorded,
    )
    if snap_sua_region:
        rkey = ("hcsua_cents", f"region:{snap_sua_region.strip().lower()}")
        if rkey in resolved:
            return resolved[rkey], None

    # Each agency sets its own allowance; no federal amount stands in (7 CFR 273.9(d)(6)(iii)).
    for cand in (
        ("hcsua_cents", exact_dim),
        ("hcsua_cents", cap10_dim),
        ("hcsua_cents", cap6_dim),
    ):
        if cand in resolved and resolved[cand].jurisdiction_code != "us":
            return resolved[cand], None
    if ("hcsua_cents", "default") in resolved and resolved[("hcsua_cents", "default")].jurisdiction_code != "us":
        return resolved[("hcsua_cents", "default")], None
    for elec_cand in (
        ("sua_electricity_cents", exact_dim),
        ("sua_electricity_cents", cap10_dim),
        ("sua_electricity_cents", "default"),
    ):
        if elec_cand in resolved:
            return resolved[elec_cand], None
    return (
        None,
        f"No verified parameters in repository for '{jurisdiction}' on {as_of}: "
        "hcsua_cents (default)",
    )


# P.L. 119-21 sec. 10103 took effect on enactment, July 4, 2025 (USDA FNS, "SNAP Implementation of
# the One Big Beautiful Bill Act of 2025 - Treatment of Energy Assistance Payments").
ENERGY_ASSISTANCE_HCSUA_LIMIT_FROM = date(2025, 7, 4)


def resolve_snap_utility_allowance(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    hh_size: int,
    case: DwellingAndCaseFacts,
    *,
    has_elderly_or_disabled: bool = False,
) -> tuple[int, str | None, str | None]:
    """
    Resolves countable SNAP utility allowance across HCSUA, LUA, TUA, optional-SUA actuals, or none.
    Fails closed if 'lua' or 'tua' is explicitly requested in a jurisdiction lacking that tier.

    An energy assistance payment alone gives the HCSUA only to a household with an elderly or
    disabled member from July 4, 2025 (P.L. 119-21 sec. 10103).
    """
    tier: UtilityAllowanceTier
    if case.utility_allowance_tier is not None:
        tier = case.utility_allowance_tier
    elif case.has_heating_cooling_or_liheap_gt_20 and (
        has_elderly_or_disabled
        or not case.heating_cooling_only_from_energy_assistance
        or as_of < ENERGY_ASSISTANCE_HCSUA_LIMIT_FROM
    ):
        tier = "hcsua"
    elif case.actual_monthly_utilities_cents is not None and case.actual_monthly_utilities_cents > 0:
        tier = "hcsua"
    else:
        tier = "none"

    if tier == "none":
        return 0, None, None

    opt_check = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=[("sua_mandatory_flag", "default"), ("tua_cents", "default")],
        as_of_recorded=case.as_of_recorded,
    )
    is_optional_sua = (
        ("sua_mandatory_flag", "default") in opt_check
        and opt_check[("sua_mandatory_flag", "default")].value_int == 0
    )

    if tier == "hcsua":
        # U.S. Virgin Islands has no standardized HCSUA/LUA (actuals or $34 TUA under 7 CFR 273.9(d)(6)(iii))
        if jurisdiction == "vi":
            if case.actual_monthly_utilities_cents is not None:
                return (
                    max(0, case.actual_monthly_utilities_cents),
                    "7 CFR sec. 273.9(d)(6)(iii) (USVI Actual Utility Expenses)",
                    None,
                )
            if ("tua_cents", "default") in opt_check:
                t_rec = opt_check[("tua_cents", "default")]
                return t_rec.value_int, t_rec.citation, None
            return 0, None, None

        rec, err = resolve_snap_hcsua_param(
            repo,
            jurisdiction,
            as_of,
            hh_size,
            case.as_of_recorded,
            snap_sua_region=case.snap_sua_region,
        )
        if err or rec is None:
            return 0, None, err
        std_val = rec.value_int
        if is_optional_sua and case.actual_monthly_utilities_cents is not None:
            if case.actual_monthly_utilities_cents > std_val:
                return (
                    case.actual_monthly_utilities_cents,
                    "7 CFR sec. 273.9(d)(6)(iii)(E) (Optional SUA State Actual Utility Expense)",
                    None,
                )
        return std_val, rec.citation, None

    pkey = "lua_cents" if tier == "lua" else "tua_cents"
    eff_sz = max(1, hh_size)
    dims: list[tuple[str, str]] = []
    if case.snap_sua_region:
        dims.append((pkey, f"region:{case.snap_sua_region.strip().lower()}"))
    dims.extend(
        [
            (pkey, f"hh_size:{min(10, eff_sz)}"),
            (pkey, f"hh_size:{min(6, eff_sz)}"),
            (pkey, "default"),
        ]
    )
    resolved = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=dims,
        as_of_recorded=case.as_of_recorded,
    )
    chosen: ParameterRecord | None = None
    for dk in dims:
        if dk in resolved:
            chosen = resolved[dk]
            break
    if chosen is None:
        if is_optional_sua and tier == "lua" and case.actual_monthly_utilities_cents is not None:
            return (
                max(0, case.actual_monthly_utilities_cents),
                "7 CFR sec. 273.9(d)(6)(iii)(E) (Optional SUA State Actual Utility Expense)",
                None,
            )
        return (
            0,
            None,
            f"No verified '{pkey}' parameter in repository for '{jurisdiction}' on {as_of}.",
        )
    if is_optional_sua and case.actual_monthly_utilities_cents is not None:
        if case.actual_monthly_utilities_cents > chosen.value_int:
            return (
                case.actual_monthly_utilities_cents,
                "7 CFR sec. 273.9(d)(6)(iii)(E) (Optional SUA State Actual Utility Expense)",
                None,
            )
    return chosen.value_int, chosen.citation, None


def resolve_snap_gross_limit_param(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    has_elderly_or_disabled: bool,
    has_dependent_care: bool,
    has_earned_income: bool,
    has_ipv_or_sanction: bool,
    as_of_recorded: datetime | None = None,
) -> tuple[ParameterRecord | None, str | None]:
    """
    Resolves SNAP gross income limit bps, handling:
      1. IPV / work-rule sanction disqualification of BBCE (drops to federal 130% FPL).
      2. 3-tier BBCE jurisdictions (e.g. New York: 200% aged/disabled or dep care,
         150% earned income, 130% general).
      3. Standard BBCE or federal 130% default.
    """
    if has_ipv_or_sanction:
        fed_res = repo.resolve_parameters(
            jurisdiction="us",
            as_of=as_of,
            keys_and_dimensions=[("snap_gross_limit_bps", "default")],
            as_of_recorded=as_of_recorded,
        )
        fed_rec = fed_res.get(("snap_gross_limit_bps", "default"))
        if fed_rec is None:
            return None, f"Missing federal snap_gross_limit_bps on {as_of}."
        return fed_rec, None

    if has_elderly_or_disabled or has_dependent_care:
        tier_dim = "tier:aged_disabled_or_dep_care"
    elif has_earned_income:
        tier_dim = "tier:earned_income"
    else:
        tier_dim = "tier:general"

    resolved = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=[
            ("snap_gross_limit_bps", tier_dim),
            ("snap_gross_limit_bps", "default"),
        ],
        as_of_recorded=as_of_recorded,
    )
    if ("snap_gross_limit_bps", tier_dim) in resolved:
        return resolved[("snap_gross_limit_bps", tier_dim)], None
    if ("snap_gross_limit_bps", "default") in resolved:
        return resolved[("snap_gross_limit_bps", "default")], None
    return (
        None,
        f"No verified 'snap_gross_limit_bps' parameter for '{jurisdiction}' on {as_of}.",
    )


def resolve_snap_bbce_raised_gross_limit(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    *,
    has_elderly_or_disabled: bool,
    has_ipv_or_sanction: bool,
    as_of_recorded: datetime | None = None,
) -> tuple[ParameterRecord, ParameterRecord] | None:
    """The higher broad-based categorical eligibility gross limit that a jurisdiction gives only
    to a household with resources at or under its BBCE asset limit, and that asset limit.

    The USDA BBCE chart (page updated November 18, 2026) ties Texas's 165% to $5,000 and
    Nebraska's 165% to $25,000 in liquid assets for every household. Arkansas gives 165% only to
    a household with an elderly or disabled member (its figure has that dimension) and 130% to
    others, each with $5,500. None where no such limit applies to this household, or where a
    disqualified member takes the household out of categorical eligibility.
    """
    if has_ipv_or_sanction:
        return None
    dimensions = ["elderly_or_disabled", "default"] if has_elderly_or_disabled else ["default"]
    resolved = repo.resolve_parameters(
        jurisdiction,
        as_of,
        [
            *(("snap_bbce_conditional_gross_limit_bps", dimension) for dimension in dimensions),
            ("bbce_asset_limit_cents", "default"),
        ],
        as_of_recorded,
    )
    asset_limit = resolved.get(("bbce_asset_limit_cents", "default"))
    if asset_limit is None:
        return None
    for dimension in dimensions:
        raised = resolved.get(("snap_bbce_conditional_gross_limit_bps", dimension))
        if raised is not None:
            return raised, asset_limit
    return None


def resolve_phl_wage_tax_year_rates_ppm(
    repo: PolicyRepositoryProtocol,
    as_of: date,
    residency: str,
    as_of_recorded: datetime | None = None,
) -> tuple[int, int, list[str]] | None:
    """Philadelphia's wage tax rates for the two halves of the tax year of `as_of`: the rate in
    force on January 1 and the one from July 1, when the City changes it each year, with their
    citations. Where only one half's rate is stored, it stands for both halves. None when neither
    is stored."""
    key = ("phl_wage_tax_standard_rate_ppm", residency)
    halves = [
        repo.resolve_parameters("phl", day, [key], as_of_recorded).get(key)
        for day in (date(as_of.year, 1, 1), date(as_of.year, 7, 1))
    ]
    found = [rec for rec in halves if rec is not None]
    if not found:
        return None
    first, second = (halves[0] or found[0]), (halves[1] or found[-1])
    return first.value_int, second.value_int, sorted({first.citation, second.citation})


def phl_wage_tax_withheld_cents(annual_wages_cents: int, first_half_ppm: int, second_half_ppm: int) -> int:
    """The wage tax withheld on wages paid evenly through the year, half at each rate, rounded to
    the cent."""
    return (annual_wages_cents * (first_half_ppm + second_half_ppm) + 1_000_000) // 2_000_000


def compute_irs_eic_table_credit_cents(
    income_cents: int,
    max_credit_cents: int,
    phase_in_bps: int,
    phase_out_bps: int,
    phase_out_start_cents: int,
    completed_phaseout_cents: int,
) -> int:
    """
    Computes federal EITC in whole dollars (returned as cents ending in 00) using the
    IRS Form 1040 / Publication 596 Earned Income Credit (EIC) Table method.
    """
    income_dollars = (income_cents + 50) // 100
    completed_dollars = completed_phaseout_cents // 100
    if income_dollars <= 0 or income_dollars >= completed_dollars:
        return 0

    low_dollars = (income_dollars // 50) * 50
    high_dollars = min(low_dollars + 50, completed_dollars)
    midpoint_cents = ((low_dollars + high_dollars) * 100) // 2

    phased_in_1e4 = min(max_credit_cents * 10_000, midpoint_cents * phase_in_bps)
    excess_cents = max(0, midpoint_cents - phase_out_start_cents)
    raw_credit_1e4 = max(0, phased_in_1e4 - (excess_cents * phase_out_bps))
    whole_dollars = (raw_credit_1e4 + 500_000) // 1_000_000
    return whole_dollars * 100


def compute_nyc_eitc_rate_bps(
    nyagi_dollars: int,
    band_rates: dict[str, int],
    band_thresholds: dict[str, int],
    slope_per_dollar_1e6: int,
) -> int:
    """Computes the 4-decimal Form IT-215 Worksheet C NYC EIC rate in integer bps."""
    t1 = band_thresholds["t1_5000"] // 100
    t2 = band_thresholds["t2_7500"] // 100
    t3 = band_thresholds["t3_15000"] // 100
    t4 = band_thresholds["t4_17500"] // 100
    t5 = band_thresholds["t5_20000"] // 100
    t6 = band_thresholds["t6_22500"] // 100
    t7 = band_thresholds["t7_40000"] // 100
    t8 = band_thresholds["t8_42500"] // 100

    r_30 = band_rates["under_5000"]
    r_25 = band_rates["7500_to_15000"]
    r_20 = band_rates["17500_to_20000"]
    r_15 = band_rates["22500_to_40000"]
    r_10 = band_rates["42500_plus"]

    def _ramp_reduction_bps(excess_d: int) -> int:
        return (excess_d * slope_per_dollar_1e6 + 50) // 100

    if nyagi_dollars < t1:
        return r_30
    if nyagi_dollars < t2:
        return r_30 - _ramp_reduction_bps(nyagi_dollars - (t1 - 1))
    if nyagi_dollars < t3:
        return r_25
    if nyagi_dollars < t4:
        return r_25 - _ramp_reduction_bps(nyagi_dollars - (t3 - 1))
    if nyagi_dollars < t5:
        return r_20
    if nyagi_dollars < t6:
        return r_20 - _ramp_reduction_bps(nyagi_dollars - (t5 - 1))
    if nyagi_dollars < t7:
        return r_15
    if nyagi_dollars < t8:
        return r_15 - _ramp_reduction_bps(nyagi_dollars - (t7 - 1))
    return r_10


# IRS Form 1040 instructions: taxable income under $100,000 must use the Tax Table. Its rows are
# $0 to $5, $5 to $15, $15 to $25, then $25 wide to $3,000 and $50 wide to $100,000, and each
# row's tax is the tax on the row's midpoint, rounded to the dollar.
TAX_TABLE_LIMIT_CENTS = 10_000_000


def tax_table_income_cents(taxable_cents: int) -> int:
    """The income the Tax Table taxes for this taxable income: its row's midpoint under
    $100,000 (0 for the $0 to $5 row), and the income itself from $100,000."""
    if taxable_cents >= TAX_TABLE_LIMIT_CENTS:
        return taxable_cents
    dollars = taxable_cents // 100
    if dollars < 5:
        return 0
    if dollars < 15:
        return 1_000
    if dollars < 25:
        return 2_000
    if dollars < 3_000:
        return (25 + 25 * ((dollars - 25) // 25)) * 100 + 1_250
    return (3_000 + 50 * ((dollars - 3_000) // 50)) * 100 + 2_500


def compute_federal_regular_tax_cents(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    filing_status: FilingStatus,
    annual_agi_cents: int,
    senior_filer_count: int,
    as_of_recorded: datetime | None = None,
) -> tuple[int | None, int, str | None, str | None]:
    """
    Computes Form 1040 regular income tax liability in whole-dollar cents from parameterized
    standard deductions, P.L. 119-21 enhanced senior deductions, and 7-bracket progressive
    schedules (26 U.S.C. secs. 1(j), 63(c), IRS Rev. Proc. 2024-40 & 2025-32).
    """
    st_dim = (
        "mfj"
        if filing_status == "married_filing_jointly"
        else ("hoh" if filing_status == "head_of_household" else "single")
    )
    specs: list[tuple[str, str]] = [
        ("fed_standard_deduction_cents", st_dim),
        ("fed_senior_deduction_cents", "per_person"),
        (
            "fed_senior_deduction_cents",
            "magi_phaseout_mfj" if st_dim == "mfj" else "magi_phaseout_single",
        ),
    ]
    for b_idx in range(1, 8):
        specs.append(("fed_tax_bracket_rate_bps", f"b{b_idx}"))
        if b_idx <= 6:
            specs.append(("fed_tax_bracket_upper_cents", f"{st_dim}:b{b_idx}"))

    params, err = _require_params(repo, jurisdiction, as_of, specs, as_of_recorded)
    if err or params is None:
        return None, 0, None, err

    std_ded = params[("fed_standard_deduction_cents", st_dim)].value_int
    sr_per = params[("fed_senior_deduction_cents", "per_person")].value_int
    sr_phase_key = "magi_phaseout_mfj" if st_dim == "mfj" else "magi_phaseout_single"
    sr_phase_start = params[("fed_senior_deduction_cents", sr_phase_key)].value_int
    cite = params[("fed_tax_bracket_rate_bps", "b1")].citation

    raw_sr_ded = senior_filer_count * sr_per
    if raw_sr_ded > 0 and annual_agi_cents > sr_phase_start:
        sr_reduction = ((annual_agi_cents - sr_phase_start) * 600) // 10_000
        sr_ded = max(0, raw_sr_ded - sr_reduction)
    else:
        sr_ded = raw_sr_ded

    taxable_cents = max(0, annual_agi_cents - std_ded - sr_ded)
    if taxable_cents == 0:
        return 0, 0, cite, None

    uppers = [
        params[("fed_tax_bracket_upper_cents", f"{st_dim}:b{i}")].value_int
        for i in range(1, 7)
    ]
    rates = [params[("fed_tax_bracket_rate_bps", f"b{i}")].value_int for i in range(1, 8)]

    table_cents = tax_table_income_cents(taxable_cents)
    tax_1e4 = 0
    prev_upper = 0
    for idx, upper_c in enumerate(uppers):
        if table_cents <= prev_upper:
            break
        slice_cents = min(table_cents, upper_c) - prev_upper
        tax_1e4 += slice_cents * rates[idx]
        prev_upper = upper_c

    if table_cents > prev_upper:
        tax_1e4 += (table_cents - prev_upper) * rates[6]

    whole_tax_dollars = (tax_1e4 + 500_000) // 1_000_000
    return whole_tax_dollars * 100, taxable_cents, cite, None




# A jurisdiction whose CHIP limit for children 6 to 18 differs from its limit for younger children
# holds that limit under this dimension; every other child uses the "default" row.
CHIP_LIMIT_AGE_6_18 = "age:6_18"


def resolve_chip_child_limit(
    repo: PolicyRepositoryProtocol,
    jurisdiction: str,
    as_of: date,
    age: int | None,
    as_of_recorded: datetime | None = None,
    county_fips: str | None = None,
) -> ParameterRecord | None:
    """The CHIP income limit row for a child of this age and county: the county's row where the
    jurisdiction has one (California's three counties), then the age 6 to 18 row where the
    child is 6 or older, else the default row."""
    county_dim = f"county_fips:{county_fips}" if county_fips else None
    keys = [
        ("chip_child_magi_limit_bps", CHIP_LIMIT_AGE_6_18),
        ("chip_child_magi_limit_bps", "default"),
    ]
    if county_dim:
        keys.append(("chip_child_magi_limit_bps", county_dim))
    found = repo.resolve_parameters(
        jurisdiction=jurisdiction,
        as_of=as_of,
        keys_and_dimensions=keys,
        as_of_recorded=as_of_recorded,
    )
    if county_dim and (county := found.get(("chip_child_magi_limit_bps", county_dim))) is not None:
        return county
    older = found.get(("chip_child_magi_limit_bps", CHIP_LIMIT_AGE_6_18))
    if older is not None and age is not None and age >= 6:
        return older
    return found.get(("chip_child_magi_limit_bps", "default"))
