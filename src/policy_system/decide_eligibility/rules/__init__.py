"""Statutory Rules-as-Code, household unit partitioning, non-financial & raw asset ledgers, 61-jurisdiction QF_LIA Rule IR compilers, and lifecycle reporting."""

from __future__ import annotations

from policy_system.decide_eligibility.rules.change_reporting import (
    CertificationLifecycleReport,
    ChangeReportingAlert,
    ProgramLifecycleClock,
    evaluate_certification_lifecycle_and_reporting,
)
from policy_system.decide_eligibility.rules.healthcare_ir import (
    build_aca_aptc_rule_ir,
    build_basic_health_program_rule_ir,
    build_medicare_savings_program_rule_ir,
    build_part_d_lis_rule_ir,
    compute_age_rated_slcsp_annual_cents,
    resolve_aca_age_curve_factor_millis,
)
from policy_system.decide_eligibility.rules.housing_and_work_ir import (
    build_lifeline_rule_ir,
    build_pfml_rule_ir,
    build_section8_hcv_rule_ir,
    build_ssi_with_state_ssp_rule_ir,
    build_unemployment_insurance_rule_ir,
)
from policy_system.decide_eligibility.rules.ir_ast import (
    ALL_IR_PROGRAM_NAMES,
    IRProgramName,
    ProgramRuleSpec,
)
from policy_system.decide_eligibility.rules.ir_household_bundle import (
    compile_household_ir_bundle,
    evaluate_compiled_ir_bundle_at_wage,
    prune_household_program_unknowns,
)
from policy_system.decide_eligibility.rules.ir_z3 import prove_python_z3_equivalence
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    CompiledResourceLedger,
    FinancialAccountAsset,
    MaternalAndHealthcareNonFinancialSummary,
    SnapMixedStatusBudget,
    TanfNonFinancialUnitSummary,
    VehicleAsset,
    compile_program_countable_resources,
    compute_snap_mixed_status_and_sanction_budget,
    evaluate_maternal_and_healthcare_gates,
    evaluate_tanf_unit_and_time_limits,
)
from policy_system.decide_eligibility.rules.nutrition_ir import (
    build_school_meals_rule_ir,
    build_summer_ebt_rule_ir,
    build_territory_nap_rule_ir,
    build_wic_rule_ir,
)
from policy_system.decide_eligibility.rules.state_income_tax_ir import (
    build_state_income_tax_rule_ir,
    build_state_pit_steps_and_expr,
)
from policy_system.decide_eligibility.rules.tax_and_local_ir import (
    build_cdctc_rule_ir,
    build_chicago_emergency_rental_rule_ir,
    build_chicago_ubr_rule_ir,
    build_cook_county_ptax_rule_ir,
    build_nyc_fair_fares_rule_ir,
    build_nyc_rent_freeze_rule_ir,
    build_nyc_school_tax_credit_rule_ir,
    build_phl_bsrp_rule_ir,
    build_phl_tap_water_rule_ir,
    build_phl_uesf_rule_ir,
    build_savers_match_rule_ir,
    build_state_ctc_rule_ir,
)

__all__ = [
    "ALL_IR_PROGRAM_NAMES",
    "CertificationLifecycleReport",
    "ChangeReportingAlert",
    "CompiledResourceLedger",
    "FinancialAccountAsset",
    "IRProgramName",
    "MaternalAndHealthcareNonFinancialSummary",
    "ProgramLifecycleClock",
    "ProgramRuleSpec",
    "SnapMixedStatusBudget",
    "TanfNonFinancialUnitSummary",
    "VehicleAsset",
    "build_aca_aptc_rule_ir",
    "build_basic_health_program_rule_ir",
    "build_cdctc_rule_ir",
    "build_chicago_emergency_rental_rule_ir",
    "build_chicago_ubr_rule_ir",
    "build_cook_county_ptax_rule_ir",
    "build_lifeline_rule_ir",
    "build_medicare_savings_program_rule_ir",
    "build_nyc_fair_fares_rule_ir",
    "build_nyc_rent_freeze_rule_ir",
    "build_nyc_school_tax_credit_rule_ir",
    "build_part_d_lis_rule_ir",
    "build_pfml_rule_ir",
    "build_phl_bsrp_rule_ir",
    "build_phl_tap_water_rule_ir",
    "build_phl_uesf_rule_ir",
    "build_savers_match_rule_ir",
    "build_school_meals_rule_ir",
    "build_section8_hcv_rule_ir",
    "build_ssi_with_state_ssp_rule_ir",
    "build_state_ctc_rule_ir",
    "build_state_income_tax_rule_ir",
    "build_state_pit_steps_and_expr",
    "build_summer_ebt_rule_ir",
    "build_territory_nap_rule_ir",
    "build_unemployment_insurance_rule_ir",
    "build_wic_rule_ir",
    "compile_household_ir_bundle",
    "compile_program_countable_resources",
    "compute_age_rated_slcsp_annual_cents",
    "compute_snap_mixed_status_and_sanction_budget",
    "evaluate_certification_lifecycle_and_reporting",
    "evaluate_compiled_ir_bundle_at_wage",
    "evaluate_maternal_and_healthcare_gates",
    "evaluate_tanf_unit_and_time_limits",
    "prove_python_z3_equivalence",
    "prune_household_program_unknowns",
    "resolve_aca_age_curve_factor_millis",
]
