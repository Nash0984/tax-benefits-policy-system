"""Each quality control element code names the FNS Handbook 310 element it stands for."""

from __future__ import annotations

import re
from pathlib import Path

from policy_system.check_documents.calibration import (
    DEFAULT_ERROR_ELEMENT_SUBFIELDS,
    FNS_HANDBOOK_310_ELEMENT_NAMES,
)

# Copied from the FNS Handbook 310 table of contents (QC Policy Memo 26-06).
HANDBOOK_310_ELEMENTS = {
    "161": "Time Limited Participation",
    "170": "Social Security Number",
    "311": "Wages and Salaries",
    "363": "Shelter Deduction",
    "364": "Standard Utility Allowance",
    "365": "Medical Deduction",
}


def test_every_named_code_matches_the_handbook() -> None:
    for code, name in FNS_HANDBOOK_310_ELEMENT_NAMES.items():
        assert HANDBOOK_310_ELEMENTS[code.removeprefix("FNS-310-")] == name


def test_every_calibration_code_has_a_handbook_name() -> None:
    assert set(DEFAULT_ERROR_ELEMENT_SUBFIELDS) <= set(FNS_HANDBOOK_310_ELEMENT_NAMES)


def test_work_hours_are_filed_under_the_time_limit_not_social_security_numbers() -> None:
    assert "hours_worked" in DEFAULT_ERROR_ELEMENT_SUBFIELDS["FNS-310-161"]
    assert "FNS-310-170" not in DEFAULT_ERROR_ELEMENT_SUBFIELDS


def test_utility_fields_are_filed_under_the_standard_utility_allowance() -> None:
    assert "utility_obligation_type" in DEFAULT_ERROR_ELEMENT_SUBFIELDS["FNS-310-364"]
    assert "heating_cooling_indicator" in DEFAULT_ERROR_ELEMENT_SUBFIELDS["FNS-310-364"]


def test_pre_issuance_findings_use_the_handbook_name_for_their_code() -> None:
    source = Path("src/policy_system/work_a_case/quality_control/pre_issuance.py").read_text()
    pairs = re.findall(r'element_code="(FNS-310-\d+)",\s*element_name="([^"]+)"', source)
    assert pairs
    for code, name in pairs:
        assert FNS_HANDBOOK_310_ELEMENT_NAMES[code] == name
