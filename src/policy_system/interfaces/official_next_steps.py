"""Official next steps: verified government links for a jurisdiction and program.

Each link was checked against the agency's own site. When no program-specific link is verified
for a jurisdiction, the general link for that jurisdiction (or the federal one) is offered.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

VERIFIED_REFERRALS = [
    {
        "jurisdiction": "us",
        "program": "*",
        "title": "USA.gov benefits finder",
        "description": "Use the federal benefits finder to locate official program and agency "
        "information.",
        "url": "https://www.usa.gov/benefit-finder",
        "source_label": "USA.gov",
        "scope": "general",
    },
    {
        "jurisdiction": "pa",
        "program": "*",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage Pennsylvania health and human services benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "general",
    },
    {
        "jurisdiction": "phl",
        "program": "*",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage Pennsylvania health and human services benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "general",
    },
    {
        "jurisdiction": "ny",
        "program": "*",
        "title": "New York myBenefits",
        "description": "Use New York's official benefits portal.",
        "url": "https://mybenefits.ny.gov/mybenefits/begin",
        "source_label": "New York State",
        "scope": "general",
    },
    {
        "jurisdiction": "nyc",
        "program": "*",
        "title": "NYC ACCESS HRA",
        "description": "Apply for or manage New York City benefits through ACCESS HRA.",
        "url": "https://a069-access.nyc.gov/",
        "source_label": "New York City Department of Social Services / HRA",
        "scope": "general",
    },
    {
        "jurisdiction": "va",
        "program": "*",
        "title": "Virginia CommonHelp",
        "description": "Apply for or manage Virginia assistance programs.",
        "url": "https://commonhelp.virginia.gov/",
        "source_label": "Virginia Department of Social Services",
        "scope": "general",
    },
    {
        "jurisdiction": "pa",
        "program": "snap",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage SNAP and other Pennsylvania benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "program",
    },
    {
        "jurisdiction": "phl",
        "program": "snap",
        "title": "Pennsylvania COMPASS",
        "description": "Apply for or manage SNAP and other Pennsylvania benefits.",
        "url": "https://www.compass.dhs.pa.gov/",
        "source_label": "Pennsylvania Department of Human Services",
        "scope": "program",
    },
    {
        "jurisdiction": "phl",
        "program": "philadelphia homestead exemption",
        "title": "Philadelphia Homestead Exemption",
        "description": "Read Philadelphia's official Homestead Exemption instructions.",
        "url": "https://www.phila.gov/services/payments-assistance-taxes/taxes/property-and-real-estate-taxes/get-real-estate-tax-relief/get-the-homestead-exemption/",
        "source_label": "City of Philadelphia",
        "scope": "program",
    },
    {
        "jurisdiction": "phl",
        "program": "philadelphia longtime owner occupants program",
        "title": "Philadelphia LOOP",
        "description": "Read Philadelphia's official Longtime Owner Occupants Program "
        "instructions.",
        "url": "https://www.phila.gov/services/payments-assistance-taxes/payment-plans-and-assistance-programs/income-based-programs-for-residents/apply-for-the-longtime-owner-occupants-program-loop/",
        "source_label": "City of Philadelphia",
        "scope": "program",
    },
    {
        "jurisdiction": "us",
        "program": "vita",
        "title": "IRS free tax preparation",
        "description": "Find free tax return preparation assistance through the IRS.",
        "url": "https://www.irs.gov/individuals/free-tax-return-preparation-for-qualifying-taxpayers",
        "source_label": "Internal Revenue Service",
        "scope": "program",
    },
]


class ReferralItem(BaseModel):
    program: str
    jurisdiction: str
    title: str
    description: str
    url: str
    source_label: str
    scope: Literal["program", "general"]


class ReferralResponse(BaseModel):
    program: str
    jurisdiction: str
    referrals: list[ReferralItem]
    message: str


def uncovered_jurisdiction_message(requested: str, covered: list[str], subject: str) -> str:
    """Plain-words 404 text for a jurisdiction the service does not cover."""
    listing = ", ".join(covered) if covered else "none"
    return (
        f"No {subject} are available for '{requested}' because it is not a covered "
        f"jurisdiction. Covered jurisdictions: {listing}. Federal rules apply as the "
        "fallback, so use jurisdiction 'us' for the federal baseline."
    )
