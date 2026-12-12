"""Plain steps and the governing source for each navigator service area (SNAP outreach, ACA,
benefits access, VITA). Shown on pages for people helping someone else."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

NavigatorServiceArea = Literal["snap_outreach", "aca_navigation", "benefits_access", "vita"]


class NavigatorGuidance(BaseModel):
    service_area: NavigatorServiceArea
    title: str
    steps: list[str]
    source_title: str
    source_url: str


NAVIGATOR_SERVICES: dict[NavigatorServiceArea, NavigatorGuidance] = {
    "snap_outreach": NavigatorGuidance(
        service_area="snap_outreach",
        title="SNAP outreach",
        steps=[
            "Explain SNAP availability, application procedures, and household rights and "
            "responsibilities.",
            "Use the selected jurisdiction and effective date to look up source-backed rules.",
            "Help the household identify missing application information; the administering "
            "agency decides eligibility.",
        ],
        source_title="7 CFR sec. 272.5: Program informational activities",
        source_url="https://www.govinfo.gov/content/pkg/CFR-2025-title7-vol4/xml/CFR-2025-title7-vol4-sec272-5.xml",
    ),
    "aca_navigation": NavigatorGuidance(
        service_area="aca_navigation",
        title="ACA navigation",
        steps=[
            "Provide unbiased help understanding Marketplace coverage options and enrollment "
            "forms.",
            "Use official Marketplace assistance for plan selection and enrollment; this app does "
            "not compare Marketplace plans or enroll anyone.",
            "Do not treat this account role as Navigator training or certification. Navigator "
            "services are free to consumers.",
        ],
        source_title="HealthCare.gov: Navigator",
        source_url="https://www.healthcare.gov/glossary/navigator/",
    ),
    "benefits_access": NavigatorGuidance(
        service_area="benefits_access",
        title="Benefits access",
        steps=[
            "Explore the household's needs across food, health coverage, housing, and financial "
            "assistance.",
            "Review missing facts and each program's source-backed screening result without "
            "promising approval.",
            "Use official program application channels and confirm requirements with the "
            "administering agency.",
        ],
        source_title="USAGov: Government benefits",
        source_url="https://www.usa.gov/benefits",
    ),
    "vita": NavigatorGuidance(
        service_area="vita",
        title="VITA assistance",
        steps=[
            "Help the taxpayer identify documents needed for a tax-preparation appointment.",
            "Confirm the site's available services and the volunteer's certification before "
            "preparation; this account role is not IRS certification.",
            "Protect taxpayer confidentiality and ensure a quality review before filing. This app "
            "does not file tax returns.",
        ],
        source_title="IRS: Free tax return preparation for qualifying taxpayers",
        source_url="https://www.irs.gov/individuals/free-tax-return-preparation-for-qualifying-taxpayers",
    ),
}


def navigator_guidance(area: NavigatorServiceArea | None) -> NavigatorGuidance | None:
    return NAVIGATOR_SERVICES[area].model_copy(deep=True) if area else None
