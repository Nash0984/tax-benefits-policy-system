"""
Non-Submitting Pre-Filled State & Municipal Benefits Portal Application Packet Exporter
Across All 61 US Jurisdictions:
  - Deep canonical section & field mappings for flagship integrated eligibility portals:
    PA COMPASS, CA BenefitsCal, TX Your Texas Benefits, NYC ACCESS HRA / NY myBenefits,
    IL ABE (Application for Benefits Eligibility), and MD myMDTHINK
  - Official agency portal registry (URL, administering agency, supported programs) for all
    50 states, DC, 5 US territories (PR, GU, VI, AS, MP), and 4 municipal/county overlays
    (Philadelphia, New York City, Chicago, Cook County)
  - PercepLog Z3 QF_LIA demand-driven document verification manifest (REQUIRED_NOW vs
    POSTPONED_EXPEDITED_SNAP vs WAIVED_OR_SUPPRESSED)
  - Explicit non-submission guard (`auto_submission_supported = False`) and legal boundary
    stamp: "Calculation is not authorization."
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from policy_system.decide_eligibility.rules.evaluator import (
    DwellingAndCaseFacts,
    MultiProgramEvaluation,
    MultiProgramEvaluator,
)
from policy_system.decide_eligibility.rules.household_units import (
    PersonFact,
    partition_household_units,
)
from policy_system.decide_eligibility.rules.non_financial_and_assets import (
    compile_program_countable_resources,
    compute_snap_mixed_status_and_sanction_budget,
    evaluate_maternal_and_healthcare_gates,
    evaluate_tanf_unit_and_time_limits,
)
from policy_system.stored_records.repository import PolicyRepositoryProtocol

LEGAL_BOUNDARY_STAMP = (
    "Calculation is not authorization. This pre-filled packet prepares verified intake fields, "
    "statutory citations, and countable resource ledgers for applicant or caseworker review and "
    "manual entry into the official government portal; only the administering public agency can "
    "issue a legally binding eligibility determination."
)


class PortalRegistryEntry(BaseModel):
    jurisdiction_code: str
    portal_id: str
    portal_name: str
    agency_name: str
    official_url: str
    mapping_tier: Literal["deep_flagship", "canonical_integrated"]
    supported_programs: list[str]


class PortalMappedField(BaseModel):
    portal_field_id: str
    label: str
    value_formatted: str
    raw_value: str | int | bool | None
    statutory_basis: str
    verification_status: Literal["VERIFIED_OR_ATTESTED", "MISSING_REQUIRED", "DERIVED_STATUTORY"]


class PortalPacketSection(BaseModel):
    section_id: str
    section_title: str
    portal_screen_reference: str
    fields: list[PortalMappedField] = Field(default_factory=list)


class VerificationManifestItem(BaseModel):
    field_id: str
    disposition: Literal["REQUIRED_NOW", "POSTPONED_EXPEDITED_SNAP", "WAIVED_OR_SUPPRESSED"]
    authority_note: str


class ProgramEstimatedSummary(BaseModel):
    program: str
    estimated_status: str
    estimated_monthly_cents: int
    estimated_annual_cents: int
    primary_citation: str


class PortalApplicationPacket(BaseModel):
    jurisdiction: str
    as_of_date: date
    portal: PortalRegistryEntry
    auto_submission_supported: Literal[False] = False
    legal_authorization_disclaimer: str = LEGAL_BOUNDARY_STAMP
    target_programs: list[str]
    sections: list[PortalPacketSection]
    verification_manifest: list[VerificationManifestItem]
    estimated_determinations: list[ProgramEstimatedSummary]
    submission_handoff_steps: list[str]


# Official 61-Jurisdiction Benefits Portal Registry (verified .gov / official state portal domains)
_PORTAL_DATA: dict[str, tuple[str, str, str, str, Literal["deep_flagship", "canonical_integrated"], list[str]]] = {
    "us": ("us_healthcare_gov", "HealthCare.gov Federal Marketplace", "Centers for Medicare & Medicaid Services (CMS)", "https://www.healthcare.gov/", "canonical_integrated", ["ACA Marketplace and Premium Tax Credit", "Medicaid", "CHIP"]),
    "pa": ("pa_compass", "PA COMPASS", "Pennsylvania Department of Human Services (DHS)", "https://www.compass.state.pa.us/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "phl": ("pa_compass_phl", "PA COMPASS + Philly Water TAP / Revenue Relief", "PA DHS & City of Philadelphia Department of Revenue", "https://www.compass.state.pa.us/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)", "Philadelphia Tiered Assistance Program (TAP)", "Philadelphia Wage Tax Refund", "Philadelphia Homestead Exemption", "Philadelphia Longtime Owner Occupants Program"]),
    "ca": ("ca_benefitscal", "BenefitsCal", "California Department of Social Services (CDSS) & DHCS (CalSAWS)", "https://benefitscal.com/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)", "LIHEAP"]),
    "tx": ("tx_yourtexasbenefits", "Your Texas Benefits", "Texas Health and Human Services Commission (HHSC)", "https://www.yourtexasbenefits.com/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "ny": ("ny_mybenefits", "NYS myBenefits & NY State of Health", "NYS Office of Temporary and Disability Assistance (OTDA)", "https://mybenefits.ny.gov/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "Basic Health Program", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "nyc": ("nyc_access_hra", "NYC ACCESS HRA", "New York City Department of Social Services / HRA", "https://a069-access.nyc.gov/", "deep_flagship", ["SNAP", "Medicaid", "TANF", "LIHEAP", "NYC Fair Fares", "NYC Rent Freeze (SCRIE/DRIE)"]),
    "il": ("il_abe", "Illinois ABE (Application for Benefits Eligibility)", "Illinois DHS & Healthcare and Family Services (HFS)", "https://abe.illinois.gov/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "chi": ("il_abe_chi", "Illinois ABE + City of Chicago Utility Billing Relief", "Illinois DHS & City of Chicago Dept. of Finance / DFSS", "https://abe.illinois.gov/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF", "Chicago Utility Billing Relief", "Chicago Emergency Rental Assistance"]),
    "cook": ("il_abe_cook", "Illinois ABE + Cook County Assessor Relief", "Illinois DHS & Cook County Assessor's Office", "https://abe.illinois.gov/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF", "Cook County Property Tax Relief"]),
    "md": ("md_mymdthink", "Maryland myMDTHINK", "Maryland Department of Human Services (DHS)", "https://mymdthink.maryland.gov/", "deep_flagship", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "ak": ("ak_aries", "Alaska Direct / ARIES Benefits Portal", "Alaska Dept. of Health Division of Public Assistance", "https://health.alaska.gov/dpa/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "al": ("al_myalabama", "MyDHR Alabama & Insure Alabama", "Alabama Dept. of Human Resources & Medicaid Agency", "https://mydhr.alabama.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "ar": ("ar_access_arkansas", "Access Arkansas", "Arkansas Department of Human Services", "https://access.arkansas.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP"]),
    "az": ("az_hea_plus", "Health-e-Arizona Plus (HEAplus)", "Arizona DES & AHCCCS", "https://www.healthearizonaplus.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "co": ("co_peak", "Colorado PEAK", "Colorado Dept. of Human Services & HCPF", "https://coloradopeak.secure.force.com/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "ct": ("ct_connecit", "Connecticut ConneCT", "Connecticut Department of Social Services", "https://connect.ct.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP"]),
    "dc": ("dc_district_direct", "DC District Direct", "DC Department of Human Services & DHCF", "https://districtdirect.dc.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "Basic Health Program", "TANF"]),
    "de": ("de_assist", "Delaware ASSIST", "Delaware Department of Health and Social Services", "https://assist.dhss.delaware.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "fl": ("fl_myaccess", "MyACCESS Florida", "Florida Department of Children and Families", "https://myaccess.myflfamilies.com/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "ga": ("ga_gateway", "Georgia Gateway", "Georgia Division of Family & Children Services", "https://gateway.ga.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)", "WIC"]),
    "hi": ("hi_pais", "Hawaii DHS Public Assistance (PAIS) & Med-QUEST", "Hawaii Department of Human Services", "https://pais-benefits.dhs.hawaii.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "ia": ("ia_hhs_portal", "Iowa HHS Services Portal", "Iowa Department of Health and Human Services", "https://hhsservices.iowa.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "id": ("id_idalink", "Idaho idalink", "Idaho Department of Health and Welfare", "https://idalink.idaho.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "in": ("in_fssa_portal", "Indiana FSSA Benefits Portal", "Indiana Family and Social Services Administration", "https://fssabenefits.in.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "ks": ("ks_dcf_selfservice", "Kansas DCF Self-Service & KanCare", "Kansas Department for Children and Families", "https://cssp.kees.ks.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)", "LIHEAP"]),
    "ky": ("ky_kynect", "kynect Kentucky", "Kentucky Cabinet for Health and Family Services", "https://kynect.ky.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "la": ("la_cafe", "Louisiana CAFE & Medicaid Self-Service", "Louisiana DCFS & Dept. of Health", "https://www.dcfs.louisiana.gov/page/cafe-customer-portal", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "ma": ("ma_dtaconnect", "Massachusetts DTA Connect & Health Connector", "MA Dept. of Transitional Assistance & MassHealth", "https://dtaconnect.eohhs.mass.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "me": ("me_mymaineconnection", "My Maine Connection", "Maine Department of Health and Human Services", "https://www.mymaineconnection.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "mi": ("mi_mibridges", "Michigan MI Bridges", "Michigan Department of Health and Human Services", "https://newmibridges.michigan.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "mn": ("mn_mnbenefits", "MNbenefits & MNsure", "Minnesota Department of Human Services", "https://mnbenefits.mn.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "Basic Health Program", "TANF", "Child Care Assistance (CCDF)"]),
    "mo": ("mo_mydss", "Missouri myDSS", "Missouri Department of Social Services", "https://mydss.mo.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "ms": ("ms_access", "Mississippi ACCESS", "Mississippi Dept. of Human Services & Division of Medicaid", "https://www.access.ms.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP"]),
    "mt": ("mt_apply", "Apply Montana", "Montana Department of Public Health and Human Services", "https://apply.mt.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "nc": ("nc_epass", "North Carolina ePASS", "North Carolina Department of Health and Human Services", "https://epass.nc.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP"]),
    "nd": ("nd_selfservice", "North Dakota HHS Self-Service Portal", "North Dakota Health and Human Services", "https://applyforhelp.nd.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "ne": ("ne_iserve", "iServe Nebraska", "Nebraska Department of Health and Human Services", "https://iserve.nebraska.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "nh": ("nh_easy", "NH EASY", "New Hampshire Department of Health and Human Services", "https://nheasy.nh.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "nj": ("nj_mynjhelps", "MyNJHelps", "New Jersey Department of Human Services", "https://www.mynjhelps.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "nm": ("nm_yesnm", "YESNM (Your Eligibility System New Mexico)", "New Mexico Health Care Authority", "https://www.yes.state.nm.us/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "nv": ("nv_access_nevada", "Access Nevada", "Nevada Division of Welfare and Supportive Services", "https://accessnevada.dwss.nv.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP"]),
    "oh": ("oh_benefits", "Ohio Benefits Self-Service Portal", "Ohio Department of Job and Family Services & ODM", "https://benefits.ohio.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "ok": ("ok_okdhslive", "OKDHSLive! & MySoonerCare", "Oklahoma Human Services & OHCA", "https://www.okdhslive.org/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "or": ("or_one", "ONE Online (Oregon Eligibility)", "Oregon Department of Human Services & OHA", "https://one.oregon.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "Basic Health Program", "TANF", "Child Care Assistance (CCDF)"]),
    "ri": ("ri_healthyrhode", "HealthyRhode", "Rhode Island Department of Human Services", "https://healthyrhode.ri.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "sc": ("sc_benefits", "SCMeds & DSS Benefits Portal", "South Carolina DSS & SCDHHS", "https://benefitsportal.dss.sc.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "sd": ("sd_dss_portal", "South Dakota DSS Online Application", "South Dakota Department of Social Services", "https://dss.sd.gov/applyonline/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "tn": ("tn_one_dhs", "Tennessee One DHS & TennCare Connect", "Tennessee DHS & Division of TennCare", "https://onedhs.tn.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "ut": ("ut_mycase", "Utah myCase", "Utah Department of Workforce Services", "https://jobs.utah.gov/mycase/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "va": ("va_commonhelp", "Virginia CommonHelp", "Virginia Department of Social Services", "https://commonhelp.virginia.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "vt": ("vt_vermont_health_connect", "myBenefits Vermont & Vermont Health Connect", "Vermont Dept. for Children and Families", "https://dcf.vermont.gov/mybenefits", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "wa": ("wa_washington_connection", "Washington Connection & WA Healthplanfinder", "Washington DSHS & Health Benefit Exchange", "https://www.washingtonconnection.org/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "wi": ("wi_access", "Wisconsin ACCESS", "Wisconsin Department of Health Services & DCF", "https://access.wisconsin.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "Child Care Assistance (CCDF)"]),
    "wv": ("wv_wvpath", "West Virginia WV PATH", "West Virginia Department of Human Services", "https://www.wvpath.wv.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF", "LIHEAP", "Child Care Assistance (CCDF)"]),
    "wy": ("wy_wesystem", "Wyoming Eligibility System (WES)", "Wyoming Dept. of Health & Dept. of Family Services", "https://www.wesystem.wyo.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "pr": ("pr_adsef_digital", "PR.gov ADSEF Digital (PAN / TANF / Vital)", "Puerto Rico Administracion de Desarrollo Socioeconomico de la Familia", "https://servicios.pr.gov/", "canonical_integrated", ["Territory Nutrition Assistance (NAP/PAN)", "Medicaid", "CHIP", "TANF", "LIHEAP"]),
    "gu": ("gu_dphss_bes", "Guam DPHSS Bureau of Economic Security Portal", "Guam Department of Public Health and Social Services", "https://dphss.guam.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "vi": ("vi_dhs_portal", "USVI Department of Human Services Family Assistance Portal", "U.S. Virgin Islands Department of Human Services", "https://dhs.vi.gov/", "canonical_integrated", ["SNAP", "Medicaid", "CHIP", "TANF"]),
    "as": ("as_dhss_asnap", "American Samoa DHSS ASNAP & Medicaid Office", "American Samoa Dept. of Human and Social Services", "https://www.americansamoa.gov/department-of-human-social-services", "canonical_integrated", ["Territory Nutrition Assistance (NAP/PAN)", "Medicaid", "CHIP"]),
    "mp": ("mp_dcca_nap", "CNMI Nutrition Assistance Program & Medicaid Agency", "CNMI Dept. of Community and Cultural Affairs", "https://www.cnminap.gov.mp/", "canonical_integrated", ["Territory Nutrition Assistance (NAP/PAN)", "Medicaid", "CHIP", "SSI"]),
}


def list_supported_portals() -> list[PortalRegistryEntry]:
    """Returns the complete 61-jurisdiction official public benefits portal catalog."""
    out: list[PortalRegistryEntry] = []
    for code in sorted(_PORTAL_DATA.keys()):
        pid, pname, agency, url, tier, progs = _PORTAL_DATA[code]
        out.append(
            PortalRegistryEntry(
                jurisdiction_code=code,
                portal_id=pid,
                portal_name=pname,
                agency_name=agency,
                official_url=url,
                mapping_tier=tier,
                supported_programs=progs,
            )
        )
    return out


def get_portal_for_jurisdiction(jurisdiction: str) -> PortalRegistryEntry:
    key = jurisdiction.strip().lower()
    if key not in _PORTAL_DATA:
        raise ValueError(f"Unsupported jurisdiction '{jurisdiction}' for portal packet export.")
    pid, pname, agency, url, tier, progs = _PORTAL_DATA[key]
    return PortalRegistryEntry(
        jurisdiction_code=key,
        portal_id=pid,
        portal_name=pname,
        agency_name=agency,
        official_url=url,
        mapping_tier=tier,
        supported_programs=progs,
    )


def _fmt_cents(val: int | None) -> str:
    if val is None:
        return "MISSING (Verification Required)"
    return f"${val / 100:,.2f}"


def _screen_prefix(portal_id: str) -> dict[str, str]:
    if portal_id.startswith("pa_compass"):
        return {
            "roster": "COMPASS AFB-100: Household & Tax Relationships",
            "nonfin": "COMPASS AFB-210: Citizenship, Student & ABAWD/TANF Clocks",
            "maternal": "COMPASS AFB-240: Pregnancy, Unborn Sizing & 12-Month Postpartum",
            "income": "COMPASS AFB-300: Current Employment & UC 4-Quarter Wage History",
            "assets": "COMPASS AFB-400: Vehicles, Checking/Savings & Excluded Retirement",
            "expenses": "COMPASS AFB-500: Shelter, LIHEAP Heating/HCSUA & Child Care",
            "local": "Philadelphia Revenue / Water Supplement: TAP, Homestead, LOOP & Wage Tax",
        }
    if portal_id == "ca_benefitscal":
        return {
            "roster": "BenefitsCal Step 2: People, Purchase/Prepare & Tax Filing",
            "nonfin": "BenefitsCal Step 3: Immigration, CalFresh Student & CalWORKs 60-Mo Clock",
            "maternal": "BenefitsCal Step 3B: Medi-Cal Pregnancy, FCEP (322% FPL) & 12-Mo Postpartum",
            "income": "BenefitsCal Step 4: Earned/Unearned Income & EDD SDI/PFL Base Period",
            "assets": "BenefitsCal Step 5: Vehicles ($32,045 CalWORKs / BBCE CalFresh) & Accounts",
            "expenses": "BenefitsCal Step 6: Housing, SUA Utilities, Medical & Dependent Care",
            "local": "FTB 3514 Supplement: CalEITC & Young Child Tax Credit",
        }
    if portal_id == "tx_yourtexasbenefits":
        return {
            "roster": "TIERS / YTB Sec. A: People in Your Home & Food Unit",
            "nonfin": "TIERS / YTB Sec. B: Citizenship, 5-Year Bar, Student & ABAWD Work Hours",
            "maternal": "TIERS / YTB Sec. C: Pregnancy Medicaid & CHIP Perinatal (FCEP 207% FPL)",
            "income": "TIERS / YTB Sec. D: Jobs, TWC 4-Quarter Wages & Self-Employment",
            "assets": "TIERS / YTB Sec. E: Vehicles ($15,000 1st / $4,650 Add'l FMV) & Bank Accounts",
            "expenses": "TIERS / YTB Sec. F: Rent/Mortgage, HCSUA & Child Care Costs",
            "local": "Texas Local Supplement",
        }
    if portal_id in {"nyc_access_hra", "ny_mybenefits"}:
        return {
            "roster": "ACCESS HRA Sec. 1: Household Composition & Meal Unit",
            "nonfin": "ACCESS HRA Sec. 2: Immigration Status, Student & Cash Assistance Clocks",
            "maternal": "NY State of Health Sec. 3: Pregnancy, FCEP (223% FPL) & Postpartum",
            "income": "ACCESS HRA Sec. 4: Current Pay & NYS DOL Base-Period Quarters",
            "assets": "ACCESS HRA Sec. 5: Bank Accounts, Retirement Shields & Vehicles",
            "expenses": "ACCESS HRA Sec. 6: Contract Rent, Heating/Cooling SUA & Child Care",
            "local": "NYC Supplement: Fair Fares NYC, SCRIE/DRIE Rent Freeze & NYC-210",
        }
    if portal_id.startswith("il_abe"):
        return {
            "roster": "ABE Module 1: People in Home & Tax/MAGI Relationships",
            "nonfin": "ABE Module 2: Immigration, SNAP Work/Student & TANF 60-Month Clock",
            "maternal": "ABE Module 3: Moms & Babies / FCEP (213% FPL) & 12-Mo Postpartum",
            "income": "ABE Module 4: Monthly Pay & IDES 4-Quarter Wage History",
            "assets": "ABE Module 5: Liquid Accounts, Retirement Exclusions & Vehicles",
            "expenses": "ABE Module 6: Shelter, Heating SUA & CCAP Dependent Care",
            "local": "Chicago / Cook County Supplement: UBR Water Relief & Assessor Exemptions",
        }
    if portal_id == "md_mymdthink":
        return {
            "roster": "myMDTHINK Sec. 1: Household Roster & MAGI Unit",
            "nonfin": "myMDTHINK Sec. 2: Citizenship, ICHIA, Student & TCA 60-Month Clock",
            "maternal": "myMDTHINK Sec. 3: HealthyKids / FCEP (264% FPL) & 12-Mo Postpartum",
            "income": "myMDTHINK Sec. 4: Wages, MD DOL Quarters & FAMLI Base Period",
            "assets": "myMDTHINK Sec. 5: Accounts, 26 USC 6409 Refund Shield & Vehicles",
            "expenses": "myMDTHINK Sec. 6: Rent, MEAP/EUSP Heating & Child Care Scholarship",
            "local": "Maryland Local Supplement",
        }
    return {
        "roster": "Section 1: Household Roster, Meal Unit & Tax Filing Graph",
        "nonfin": "Section 2: Citizenship, 5-Year Waiting Period, Student & Work Clocks",
        "maternal": "Section 3: Pregnancy, Unborn MAGI Sizing & Postpartum Continuity",
        "income": "Section 4: Current Monthly Income & 4-Quarter Base-Period Lookback",
        "assets": "Section 5: Raw Vehicles, Bank/Retirement Accounts & Compiled Resources",
        "expenses": "Section 6: Shelter, Utility Allowance, Medical & Dependent Care",
        "local": "Section 7: State & Municipal Tax / Utility Relief Supplement",
    }


def build_prefilled_portal_packet(
    repo: PolicyRepositoryProtocol,
    members: list[PersonFact],
    case: DwellingAndCaseFacts,
    *,
    requested_programs: list[str] | None = None,
    evaluation: MultiProgramEvaluation | None = None,
) -> PortalApplicationPacket:
    """
    Constructs an end-to-end, non-submitting pre-filled portal application packet mapped to the
    jurisdiction's official public benefits portal, backed by PercepLog Z3 verification pruning.
    """
    portal = get_portal_for_jurisdiction(case.jurisdiction)
    evaluator = MultiProgramEvaluator(repo)
    ev = evaluation if evaluation is not None else evaluator.evaluate_all(members, case)
    progs = list(requested_programs or portal.supported_programs)
    field_plan = evaluator.compute_demand_driven_target_fields(members, case, requested_programs=progs)

    units = partition_household_units(members)
    by_id = {m.person_id: m for m in members}
    snap_ids = list(units.snap_member_ids) or [m.person_id for m in members]
    verified_rent = max(
        0,
        (case.monthly_rent_or_mortgage_cents or 0)
        - max(0, case.unverified_shelter_expense_cents)
        - max(0, case.internet_fee_included_in_utility_cents),
    )
    snap_nf = compute_snap_mixed_status_and_sanction_budget(
        repo,
        case.jurisdiction,
        case.as_of_date,
        [by_id[i] for i in snap_ids],
        members,
        verified_rent_cents=verified_rent,
        abawd_geographic_waiver_active=case.abawd_geographic_waiver_active,
        as_of_recorded=case.as_of_recorded,
    )
    tanf_nf = evaluate_tanf_unit_and_time_limits(
        repo, case.jurisdiction, case.as_of_date, [by_id[i] for i in snap_ids], as_of_recorded=case.as_of_recorded
    )
    maternal_nf = evaluate_maternal_and_healthcare_gates(
        repo, case.jurisdiction, case.as_of_date, members, as_of_recorded=case.as_of_recorded
    )
    snap_res = compile_program_countable_resources(
        repo,
        "SNAP",
        case.jurisdiction,
        case.as_of_date,
        members,
        vehicles=case.vehicles,
        financial_accounts=case.financial_accounts,
        explicit_countable_resources_cents=case.countable_resources_cents,
        federal_tax_refund_cents=case.federal_tax_refund_cents,
        months_since_tax_refund_receipt=case.months_since_tax_refund_receipt,
        as_of_recorded=case.as_of_recorded,
    )
    ssi_res = compile_program_countable_resources(
        repo,
        "SSI",
        case.jurisdiction,
        case.as_of_date,
        members,
        vehicles=case.vehicles,
        financial_accounts=case.financial_accounts,
        explicit_countable_resources_cents=case.countable_resources_cents,
        federal_tax_refund_cents=case.federal_tax_refund_cents,
        months_since_tax_refund_receipt=case.months_since_tax_refund_receipt,
        is_couple=(len(units.irs_filer_ids) >= 2),
        as_of_recorded=case.as_of_recorded,
    )

    screens = _screen_prefix(portal.portal_id)
    sections: list[PortalPacketSection] = []

    # Section 1: Household Roster & Statutory Units
    sec1_fields: list[PortalMappedField] = [
        PortalMappedField(
            portal_field_id="household.physical_roster_count",
            label="Total Co-Resident Household Members",
            value_formatted=str(len(members)),
            raw_value=len(members),
            statutory_basis="7 CFR sec. 273.1 & 42 CFR sec. 435.603",
            verification_status="VERIFIED_OR_ATTESTED",
        ),
        PortalMappedField(
            portal_field_id="household.effective_snap_unit_size",
            label="Eligible SNAP Assistance Unit Size (Excluding Pro-Rata/Student Ineligibles)",
            value_formatted=str(snap_nf.effective_snap_household_size),
            raw_value=snap_nf.effective_snap_household_size,
            statutory_basis="7 CFR secs. 273.1(a) & 273.11(c)-(d)",
            verification_status="DERIVED_STATUTORY",
        ),
        PortalMappedField(
            portal_field_id="household.irs_filing_status",
            label="Derived Tax Unit Filing Status",
            value_formatted=units.irs_filing_status,
            raw_value=units.irs_filing_status,
            statutory_basis="26 U.S.C. secs. 2(b) & 152(c)-(d)",
            verification_status="DERIVED_STATUTORY",
        ),
        PortalMappedField(
            portal_field_id="household.magi_effective_size_with_unborn",
            label="Medicaid/CHIP Effective MAGI Family Size (Including Expected Babies)",
            value_formatted=str(units.primary_magi_effective_size or len(units.magi_member_ids)),
            raw_value=units.primary_magi_effective_size or len(units.magi_member_ids),
            statutory_basis="42 CFR sec. 435.603(b)",
            verification_status="DERIVED_STATUTORY",
        ),
    ]
    for m in members:
        sec1_fields.append(
            PortalMappedField(
                portal_field_id=f"member.{m.person_id}.age_and_meal_share",
                label=f"Member {m.person_id} Age & Meal Preparation",
                value_formatted=f"Age={m.age if m.age is not None else 'MISSING'}, PreparesTogether={m.purchases_and_prepares_together}",
                raw_value=m.age,
                statutory_basis="7 CFR sec. 273.1(a)-(b)",
                verification_status="MISSING_REQUIRED" if m.age is None else "VERIFIED_OR_ATTESTED",
            )
        )
    sections.append(
        PortalPacketSection(
            section_id="household_roster",
            section_title="Household Roster & Legal Unit Partition",
            portal_screen_reference=screens["roster"],
            fields=sec1_fields,
        )
    )

    # Section 2: Citizenship, 5-Year Waiting Bar, Student & ABAWD/TANF Clocks
    sec2_fields: list[PortalMappedField] = [
        PortalMappedField(
            portal_field_id="nonfin.snap_proration_ratio",
            label="SNAP Mixed-Status Pro-Rata Attribution Factor",
            value_formatted=f"{snap_nf.proration_numerator}/{snap_nf.proration_denominator}",
            raw_value=f"{snap_nf.proration_numerator}/{snap_nf.proration_denominator}",
            statutory_basis="7 CFR sec. 273.11(c)(2)",
            verification_status="DERIVED_STATUTORY",
        ),
        PortalMappedField(
            portal_field_id="nonfin.tanf_remaining_lifetime_months",
            label="State TANF Remaining Adult Lifetime Months",
            value_formatted="Unlimited (No Adult Cutoff)"
            if tanf_nf.lifetime_limit_months == 0
            else f"{tanf_nf.remaining_lifetime_months} of {tanf_nf.lifetime_limit_months} months remaining",
            raw_value=tanf_nf.remaining_lifetime_months,
            statutory_basis="42 U.S.C. sec. 608(a)(7) & State TANF Plan",
            verification_status="DERIVED_STATUTORY",
        ),
    ]
    for m in members:
        imm = m.immigration_status or "citizen_or_national"
        q_mos = m.months_in_qualified_status if m.months_in_qualified_status is not None else (
            m.years_in_qualified_status * 12 if m.years_in_qualified_status is not None else None
        )
        sec2_fields.append(
            PortalMappedField(
                portal_field_id=f"member.{m.person_id}.immigration_and_clocks",
                label=f"Member {m.person_id} Immigration, Student & ABAWD Clock",
                value_formatted=(
                    f"Status={imm}, QualifiedMonths={q_mos if q_mos is not None else 'N/A'}, "
                    f"40Qtrs={m.has_40_qualifying_quarters}, HigherEdHalfTime={m.is_higher_ed_half_time_or_more}, "
                    f"ABAWDMonthsUsed={m.abawd_countable_months_used_in_36}/3"
                ),
                raw_value=imm,
                statutory_basis="8 U.S.C. sec. 1613(a); 7 CFR secs. 273.4, 273.5 & 273.24",
                verification_status="VERIFIED_OR_ATTESTED",
            )
        )
    sections.append(
        PortalPacketSection(
            section_id="non_financial_and_clocks",
            section_title="Immigration, Student Exemptions, ABAWD & TANF Time-Limit Clocks",
            portal_screen_reference=screens["nonfin"],
            fields=sec2_fields,
        )
    )

    # Section 3: Pregnancy, Postpartum Continuity & FCEP Unborn-Child Coverage
    preg_members = [m for m in members if m.is_pregnant or m.months_postpartum is not None]
    sec3_fields: list[PortalMappedField] = [
        PortalMappedField(
            portal_field_id="maternal.postpartum_continuous_protection",
            label="Continuous Postpartum Medicaid Protection Active",
            value_formatted=f"{maternal_nf.postpartum_continuous_protected} ({maternal_nf.postpartum_protection_months}-month window)",
            raw_value=maternal_nf.postpartum_continuous_protected,
            statutory_basis="42 U.S.C. sec. 1396a(e)(16)",
            verification_status="DERIVED_STATUTORY",
        ),
        PortalMappedField(
            portal_field_id="maternal.fcep_unborn_chip_pathway",
            label="CHIP From-Conception-to-End-of-Pregnancy (FCEP) Prenatal Pathway",
            value_formatted=(
                f"Active up to {maternal_nf.fcep_unborn_chip_magi_bps // 100}% FPL"
                if maternal_nf.fcep_unborn_chip_active
                else "Not triggered"
            ),
            raw_value=maternal_nf.fcep_unborn_chip_active,
            statutory_basis="42 CFR sec. 457.10",
            verification_status="DERIVED_STATUTORY",
        ),
    ]
    for pm in preg_members:
        sec3_fields.append(
            PortalMappedField(
                portal_field_id=f"member.{pm.person_id}.maternal_status",
                label=f"Member {pm.person_id} Pregnancy / Postpartum Details",
                value_formatted=(
                    f"Pregnant={pm.is_pregnant}, ExpectedBabies={pm.expected_babies_count if pm.is_pregnant else 0}, "
                    f"MonthsPostpartum={pm.months_postpartum}, Breastfeeding={pm.is_breastfeeding}"
                ),
                raw_value=pm.is_pregnant,
                statutory_basis="42 CFR sec. 435.603(b) & 7 CFR sec. 246.7(c)",
                verification_status="VERIFIED_OR_ATTESTED",
            )
        )
    sections.append(
        PortalPacketSection(
            section_id="maternal_and_healthcare",
            section_title="Pregnancy, Postpartum Medicaid Continuity & WIC/CHIP Gates",
            portal_screen_reference=screens["maternal"],
            fields=sec3_fields,
        )
    )

    # Section 4: Current Monthly Income & 4-Quarter Base-Period Wage History
    sec4_fields: list[PortalMappedField] = [
        PortalMappedField(
            portal_field_id="income.snap_countable_wages_cents",
            label="SNAP Countable Monthly Earned Income (After Pro-Rata Attribution)",
            value_formatted=_fmt_cents(snap_nf.countable_wages_cents),
            raw_value=snap_nf.countable_wages_cents,
            statutory_basis="7 CFR secs. 273.9(b)(1) & 273.11(c)",
            verification_status="DERIVED_STATUTORY",
        ),
        PortalMappedField(
            portal_field_id="income.snap_countable_unearned_cents",
            label="SNAP Countable Monthly Unearned Income",
            value_formatted=_fmt_cents(snap_nf.countable_unearned_cents),
            raw_value=snap_nf.countable_unearned_cents,
            statutory_basis="7 CFR sec. 273.9(b)(2)",
            verification_status="DERIVED_STATUTORY",
        ),
    ]
    for m in members:
        sec4_fields.append(
            PortalMappedField(
                portal_field_id=f"member.{m.person_id}.monthly_wages",
                label=f"Member {m.person_id} Gross Monthly Earned Income",
                value_formatted=_fmt_cents(m.monthly_wages_cents),
                raw_value=m.monthly_wages_cents,
                statutory_basis="7 CFR sec. 273.9(b)(1) & 42 CFR sec. 435.603",
                verification_status="MISSING_REQUIRED" if m.monthly_wages_cents is None else "VERIFIED_OR_ATTESTED",
            )
        )
        if any(
            getattr(m, qf) is not None
            for qf in (
                "base_period_q1_wages_cents",
                "base_period_q2_wages_cents",
                "base_period_q3_wages_cents",
                "base_period_q4_wages_cents",
            )
        ):
            q_str = (
                f"Q1={_fmt_cents(m.base_period_q1_wages_cents or 0)}, "
                f"Q2={_fmt_cents(m.base_period_q2_wages_cents or 0)}, "
                f"Q3={_fmt_cents(m.base_period_q3_wages_cents or 0)}, "
                f"Q4={_fmt_cents(m.base_period_q4_wages_cents or 0)}, "
                f"LagABP={_fmt_cents(m.alternate_base_period_recent_quarter_wages_cents or 0)}"
            )
            sec4_fields.append(
                PortalMappedField(
                    portal_field_id=f"member.{m.person_id}.base_period_quarters",
                    label=f"Member {m.person_id} 4-Quarter UI/PFML Base-Period Wages",
                    value_formatted=q_str,
                    raw_value=(m.base_period_q1_wages_cents or 0)
                    + (m.base_period_q2_wages_cents or 0)
                    + (m.base_period_q3_wages_cents or 0)
                    + (m.base_period_q4_wages_cents or 0),
                    statutory_basis="26 U.S.C. sec. 3304 & State UI/PFML Base-Period Statute",
                    verification_status="VERIFIED_OR_ATTESTED",
                )
            )
    sections.append(
        PortalPacketSection(
            section_id="income_and_lookbacks",
            section_title="Current Monthly Income & 4-Quarter Base-Period Wage Lookback",
            portal_screen_reference=screens["income"],
            fields=sec4_fields,
        )
    )

    # Section 5: Raw Vehicles, Bank/Retirement Accounts & Compiled Countable Resources
    sec5_fields: list[PortalMappedField] = [
        PortalMappedField(
            portal_field_id="assets.raw_vehicles_count",
            label="Reported Household Vehicles",
            value_formatted=f"{len(case.vehicles)} vehicle(s)",
            raw_value=len(case.vehicles),
            statutory_basis="7 CFR sec. 273.8(f) & 20 CFR sec. 416.1218",
            verification_status="VERIFIED_OR_ATTESTED",
        ),
        PortalMappedField(
            portal_field_id="assets.raw_financial_accounts_count",
            label="Reported Checking, Savings, Retirement, Burial & ABLE Accounts",
            value_formatted=f"{len(case.financial_accounts)} account(s)",
            raw_value=len(case.financial_accounts),
            statutory_basis="7 U.S.C. sec. 2014(g) & 26 U.S.C. sec. 6409",
            verification_status="VERIFIED_OR_ATTESTED",
        ),
        PortalMappedField(
            portal_field_id="assets.compiled_snap_countable_cents",
            label="Compiled SNAP Countable Resources (After BBCE / Vehicle / Retirement / 6409 Exclusions)",
            value_formatted=f"{_fmt_cents(snap_res.countable_resources_cents)} (AssetTestWaived={snap_res.asset_test_waived})",
            raw_value=snap_res.countable_resources_cents,
            statutory_basis="7 CFR sec. 273.8(e)-(f) & 26 U.S.C. sec. 6409",
            verification_status="DERIVED_STATUTORY",
        ),
        PortalMappedField(
            portal_field_id="assets.compiled_ssi_countable_cents",
            label="Compiled SSI Countable Resources (1 Vehicle, $1,500 Burial/Life & $100k ABLE Excluded)",
            value_formatted=_fmt_cents(ssi_res.countable_resources_cents),
            raw_value=ssi_res.countable_resources_cents,
            statutory_basis="20 CFR secs. 416.1218, 416.1230 & 416.1231",
            verification_status="DERIVED_STATUTORY",
        ),
    ]
    sections.append(
        PortalPacketSection(
            section_id="assets_and_vehicles",
            section_title="Raw Vehicles, Financial Accounts & Program-Specific Resource Exclusions",
            portal_screen_reference=screens["assets"],
            fields=sec5_fields,
        )
    )

    # Section 6: Shelter, Utilities, Medical & Dependent Care Expenses
    total_dep_care = sum(max(0, m.monthly_dependent_care_cents) for m in members)
    total_med = sum(max(0, m.monthly_medical_expenses_cents) for m in members)
    sec6_fields: list[PortalMappedField] = [
        PortalMappedField(
            portal_field_id="expenses.monthly_rent_or_mortgage_cents",
            label="Monthly Contract Rent or Mortgage",
            value_formatted=_fmt_cents(case.monthly_rent_or_mortgage_cents),
            raw_value=case.monthly_rent_or_mortgage_cents,
            statutory_basis="7 CFR sec. 273.9(d)(6)(ii)",
            verification_status="MISSING_REQUIRED" if case.monthly_rent_or_mortgage_cents is None else "VERIFIED_OR_ATTESTED",
        ),
        PortalMappedField(
            portal_field_id="expenses.snap_prorated_rent_cents",
            label="SNAP Countable Shelter Cost (After Pro-Rata Attribution & Internet Strip)",
            value_formatted=_fmt_cents(snap_nf.countable_rent_cents),
            raw_value=snap_nf.countable_rent_cents,
            statutory_basis="7 CFR sec. 273.11(c)(2)(iii) & 7 U.S.C. sec. 2014(e)(6)",
            verification_status="DERIVED_STATUTORY",
        ),
        PortalMappedField(
            portal_field_id="expenses.dependent_care_cents",
            label="Monthly Dependent Care Expenses",
            value_formatted=_fmt_cents(total_dep_care),
            raw_value=total_dep_care,
            statutory_basis="7 CFR sec. 273.9(d)(4) & 45 CFR sec. 98.45",
            verification_status="VERIFIED_OR_ATTESTED",
        ),
        PortalMappedField(
            portal_field_id="expenses.elderly_disabled_medical_cents",
            label="Monthly Out-of-Pocket Medical Expenses (Elderly/Disabled)",
            value_formatted=_fmt_cents(total_med),
            raw_value=total_med,
            statutory_basis="7 CFR sec. 273.9(d)(3)",
            verification_status="VERIFIED_OR_ATTESTED",
        ),
    ]
    if case.zip_code or case.pha_zip_safmr_monthly_cents is not None or case.aca_rating_area_age21_slcsp_monthly_cents is not None:
        sec6_fields.append(
            PortalMappedField(
                portal_field_id="expenses.zip_and_local_benchmarks",
                label="ZIP / Rating-Area SLCSP & PHA Small Area FMR Benchmarks",
                value_formatted=(
                    f"ZIP={case.zip_code or 'Unspecified'}, "
                    f"Age21_SLCSP={_fmt_cents(case.aca_rating_area_age21_slcsp_monthly_cents) if case.aca_rating_area_age21_slcsp_monthly_cents is not None else 'State Default'}, "
                    f"ZIP_SAFMR={_fmt_cents(case.pha_zip_safmr_monthly_cents) if case.pha_zip_safmr_monthly_cents is not None else 'Regional Default'} "
                    f"({case.pha_payment_standard_pct_of_fmr}%)"
                ),
                raw_value=case.zip_code,
                statutory_basis="45 CFR sec. 147.102 & 24 CFR sec. 982.503",
                verification_status="VERIFIED_OR_ATTESTED",
            )
        )
    sections.append(
        PortalPacketSection(
            section_id="shelter_and_deductions",
            section_title="Shelter, Utility Allowance, Local Benchmarks & Deductible Expenses",
            portal_screen_reference=screens["expenses"],
            fields=sec6_fields,
        )
    )

    # Verification Manifest from PercepLog Z3 QF_LIA Planner
    manifest: list[VerificationManifestItem] = []
    rationale_join = " | ".join(field_plan.rationale[:3]) or "Active statutory branch requires leaf verification."
    for tf in field_plan.target_fields:
        manifest.append(
            VerificationManifestItem(
                field_id=tf,
                disposition="REQUIRED_NOW",
                authority_note=rationale_join,
            )
        )
    for pf in field_plan.postponed_fields:
        manifest.append(
            VerificationManifestItem(
                field_id=pf,
                disposition="POSTPONED_EXPEDITED_SNAP",
                authority_note="7 CFR sec. 273.2(i)(4)(i)(A): 7-day expedited SNAP postpones non-identity verification.",
            )
        )
    for sf in field_plan.suppressed_fields:
        manifest.append(
            VerificationManifestItem(
                field_id=sf,
                disposition="WAIVED_OR_SUPPRESSED",
                authority_note="Z3 QF_LIA open-world relevance proof or 42 CFR 435.952(c)(1) / state waiver suppresses unnecessary proof.",
            )
        )

    est_summaries = [
        ProgramEstimatedSummary(
            program=r.program,
            estimated_status=r.status,
            estimated_monthly_cents=r.monthly_amount_cents,
            estimated_annual_cents=r.annual_amount_cents,
            primary_citation=r.citations[0] if r.citations else "Statutory Rule Baseline",
        )
        for r in ev.results
    ]

    handoff_steps = [
        f"1. Open {portal.portal_name} ({portal.official_url}) administered by {portal.agency_name}.",
        "2. Enter each section's verified fields using the portal screen references in this packet.",
        "3. Upload only documents marked REQUIRED_NOW in the verification manifest (do not demand WAIVED_OR_SUPPRESSED proofs).",
        "4. Have the applicant or authorized representative review, sign, and submit directly in the agency portal (Calculation is not authorization).",
    ]

    return PortalApplicationPacket(
        jurisdiction=case.jurisdiction,
        as_of_date=case.as_of_date,
        portal=portal,
        target_programs=progs,
        sections=sections,
        verification_manifest=manifest,
        estimated_determinations=est_summaries,
        submission_handoff_steps=handoff_steps,
    )
