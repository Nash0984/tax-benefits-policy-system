from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.check_documents.document_verification_rules import (
    DocumentEvidenceRecheckRequest,
    SnapRecertificationCaseFacts,
    assess_document_evidence,
)
from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.settings import PolicySystemSettings
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository

AS_OF = date(2026, 12, 3)
NO_INFORMATION_FLAGS = {
    "information_incomplete": False,
    "information_inaccurate": False,
    "information_inconsistent": False,
    "information_outdated": False,
}


def facts_for_change(purpose: str, change_cents: int) -> SnapRecertificationCaseFacts:
    values: dict[str, object] = dict(NO_INFORMATION_FLAGS)
    if purpose == "gross_nonexempt_income":
        values.update({
            "income_source_changed": False,
            "prior_income_cents": 100_000,
            "current_income_cents": 100_000 + change_cents,
        })
    elif purpose == "medical_expense":
        values.update({
            "medical_expenses_previously_reported": True,
            "prior_medical_expense_cents": 100_000,
            "current_medical_expense_cents": 100_000 + change_cents,
        })
    elif purpose == "utility_expense":
        values.update({
            "actual_utility_expense_applies": True,
            "prior_utility_expense_cents": 100_000,
            "current_utility_expense_cents": 100_000 + change_cents,
        })
    else:
        raise AssertionError(f"Unexpected test purpose: {purpose}")
    return SnapRecertificationCaseFacts.model_validate(values)


def assess_case_facts(
    purpose: str,
    facts: SnapRecertificationCaseFacts | None,
    *,
    stage: str = "recertification",
    document_type: str = "unknown",
    candidate_fields: dict[str, int | bool | None] | None = None,
):
    repository = SeedSqlMemoryRepository()
    rules = repository.list_document_verification_rules(
        "SNAP", "pa", AS_OF, purpose, stage
    )
    return assess_document_evidence(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=AS_OF,
        verification_purpose=purpose,
        case_stage=stage,
        document_type=document_type,
        candidate_fields=candidate_fields or {},
        rules=rules,
        case_facts=facts,
    )


@pytest.mark.parametrize(
    ("purpose", "threshold_cents", "change_cents", "expected"),
    [
        ("gross_nonexempt_income", 5_000, 4_999, "NO_TRIGGER_FROM_THIS_RULE"),
        ("gross_nonexempt_income", 5_000, 5_000, "NO_TRIGGER_FROM_THIS_RULE"),
        ("gross_nonexempt_income", 5_000, 5_001, "VERIFICATION_TRIGGERED"),
        ("gross_nonexempt_income", 5_000, -4_999, "NO_TRIGGER_FROM_THIS_RULE"),
        ("gross_nonexempt_income", 5_000, -5_000, "NO_TRIGGER_FROM_THIS_RULE"),
        ("gross_nonexempt_income", 5_000, -5_001, "VERIFICATION_TRIGGERED"),
        ("medical_expense", 2_500, 2_499, "NO_TRIGGER_FROM_THIS_RULE"),
        ("medical_expense", 2_500, 2_500, "NO_TRIGGER_FROM_THIS_RULE"),
        ("medical_expense", 2_500, 2_501, "VERIFICATION_TRIGGERED"),
        ("medical_expense", 2_500, -2_499, "NO_TRIGGER_FROM_THIS_RULE"),
        ("medical_expense", 2_500, -2_500, "NO_TRIGGER_FROM_THIS_RULE"),
        ("medical_expense", 2_500, -2_501, "VERIFICATION_TRIGGERED"),
        ("utility_expense", 2_500, 2_499, "NO_TRIGGER_FROM_THIS_RULE"),
        ("utility_expense", 2_500, 2_500, "NO_TRIGGER_FROM_THIS_RULE"),
        ("utility_expense", 2_500, 2_501, "VERIFICATION_TRIGGERED"),
        ("utility_expense", 2_500, -2_499, "NO_TRIGGER_FROM_THIS_RULE"),
        ("utility_expense", 2_500, -2_500, "NO_TRIGGER_FROM_THIS_RULE"),
        ("utility_expense", 2_500, -2_501, "VERIFICATION_TRIGGERED"),
    ],
)
def test_stored_thresholds_apply_only_to_changes_above_the_boundary(
    purpose: str,
    threshold_cents: int,
    change_cents: int,
    expected: str,
) -> None:
    result = assess_case_facts(purpose, facts_for_change(purpose, change_cents))

    assert len(result.case_fact_assessments) == 1
    assessment = result.case_fact_assessments[0]
    assert assessment.threshold_cents == threshold_cents
    assert assessment.status == expected
    assert result.human_review_required is True
    assert result.status == "NO_CANDIDATE_FOUND"


def test_unknown_facts_remain_undetermined_without_becoming_zero_or_false() -> None:
    facts = SnapRecertificationCaseFacts(
        income_source_changed=False,
        prior_income_cents=None,
        current_income_cents=None,
        information_incomplete=False,
        information_inaccurate=False,
        information_inconsistent=False,
        information_outdated=None,
    )

    result = assess_case_facts("gross_nonexempt_income", facts)
    assessment = result.case_fact_assessments[0]

    assert assessment.status == "UNDETERMINED"
    assert assessment.unresolved_facts == [
        "prior_income_cents",
        "current_income_cents",
        "information_outdated",
    ]
    assert "No missing facts were assumed" in assessment.summary


def test_absent_facts_are_explicitly_undetermined() -> None:
    assessment = assess_case_facts("gross_nonexempt_income", None).case_fact_assessments[0]

    assert assessment.status == "UNDETERMINED"
    assert "income_source_changed" in assessment.unresolved_facts
    assert "prior_income_cents" in assessment.unresolved_facts
    assert "current_income_cents" in assessment.unresolved_facts


def test_changed_income_source_triggers_without_inventing_amounts() -> None:
    facts = SnapRecertificationCaseFacts(
        income_source_changed=True,
        **NO_INFORMATION_FLAGS,
    )

    assessment = assess_case_facts("gross_nonexempt_income", facts).case_fact_assessments[0]

    assert assessment.status == "VERIFICATION_TRIGGERED"
    assert assessment.unresolved_facts == []


@pytest.mark.parametrize(
    "information_flag",
    [
        "information_incomplete",
        "information_inaccurate",
        "information_inconsistent",
        "information_outdated",
    ],
)
def test_each_information_quality_exception_triggers_review(
    information_flag: str,
) -> None:
    flags = dict(NO_INFORMATION_FLAGS)
    flags[information_flag] = True
    facts = SnapRecertificationCaseFacts(
        income_source_changed=False,
        **flags,
    )

    assessment = assess_case_facts("gross_nonexempt_income", facts).case_fact_assessments[0]

    assert assessment.status == "VERIFICATION_TRIGGERED"
    assert "information-quality condition" in assessment.summary


def test_previously_unreported_medical_expenses_trigger_review_without_amounts() -> None:
    facts = SnapRecertificationCaseFacts(
        medical_expenses_previously_reported=False,
        **NO_INFORMATION_FLAGS,
    )

    assessment = assess_case_facts("medical_expense", facts).case_fact_assessments[0]

    assert assessment.status == "VERIFICATION_TRIGGERED"
    assert "not previously reported" in assessment.summary


def test_standard_utility_allowance_does_not_require_actual_utility_evidence() -> None:
    facts = SnapRecertificationCaseFacts(
        actual_utility_expense_applies=False,
        prior_utility_expense_cents=0,
        current_utility_expense_cents=20_000,
        information_incomplete=True,
    )

    assessment = assess_case_facts("utility_expense", facts).case_fact_assessments[0]

    assert assessment.status == "NOT_APPLICABLE"
    assert "standard utility allowance" in assessment.summary


def test_unknown_utility_treatment_cannot_trigger_actual_expense_rule() -> None:
    facts = SnapRecertificationCaseFacts(
        actual_utility_expense_applies=None,
        prior_utility_expense_cents=0,
        current_utility_expense_cents=20_000,
        **NO_INFORMATION_FLAGS,
    )

    assessment = assess_case_facts("utility_expense", facts).case_fact_assessments[0]

    assert assessment.status == "UNDETERMINED"
    assert assessment.unresolved_facts == ["actual_utility_expense_applies"]


def test_missing_policy_threshold_does_not_fall_back_to_a_fixed_amount() -> None:
    repository = SeedSqlMemoryRepository()
    rule = repository.list_document_verification_rules(
        "SNAP", "pa", AS_OF, "gross_nonexempt_income", "recertification"
    )[0]
    definition = dict(rule.rule_definition)
    definition.pop("policy_parameters", None)
    incomplete_rule = rule.model_copy(update={"rule_definition": definition})

    result = assess_document_evidence(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=AS_OF,
        verification_purpose="gross_nonexempt_income",
        case_stage="recertification",
        document_type="unknown",
        candidate_fields={},
        rules=[incomplete_rule],
        case_facts=facts_for_change("gross_nonexempt_income", 100_000),
    )

    assessment = result.case_fact_assessments[0]
    assert assessment.status == "UNDETERMINED"
    assert assessment.threshold_cents is None
    assert assessment.unresolved_facts == ["policy_parameters.income_change_threshold_cents"]


def test_initial_application_rules_do_not_run_recertification_threshold_checks() -> None:
    result = assess_case_facts(
        "gross_nonexempt_income",
        facts_for_change("gross_nonexempt_income", 100_000),
        stage="initial_application",
    )

    assert result.case_stage == "initial_application"
    assert result.case_fact_assessments == []


def test_assessor_uses_updated_policy_parameter_without_a_code_threshold() -> None:
    repository = SeedSqlMemoryRepository()
    rule = repository.list_document_verification_rules(
        "SNAP", "pa", AS_OF, "gross_nonexempt_income", "recertification"
    )[0]
    definition = {
        **rule.rule_definition,
        "policy_parameters": {"income_change_threshold_cents": 7_000},
    }
    result = assess_document_evidence(
        program="SNAP",
        jurisdiction="pa",
        as_of_date=AS_OF,
        verification_purpose="gross_nonexempt_income",
        case_stage="recertification",
        document_type="unknown",
        candidate_fields={},
        rules=[rule.model_copy(update={"rule_definition": definition})],
        case_facts=facts_for_change("gross_nonexempt_income", 5_001),
    )

    assert result.case_fact_assessments[0].threshold_cents == 7_000
    assert result.case_fact_assessments[0].status == "NO_TRIGGER_FROM_THIS_RULE"


def test_document_recognition_stays_separate_from_case_fact_assessment() -> None:
    result = assess_case_facts(
        "gross_nonexempt_income",
        facts_for_change("gross_nonexempt_income", 5_001),
        document_type="paystub",
        candidate_fields={"gross_pay_cents": 250_000},
    )

    assert result.status == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert result.case_fact_assessments[0].status == "VERIFICATION_TRIGGERED"
    assert result.human_review_required is True
    assert "document is acceptable" not in result.case_fact_assessments[0].summary


def test_public_recheck_returns_condition_without_echoing_case_amounts() -> None:
    repository = SeedSqlMemoryRepository()
    service = PolicyService(repository, settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    client = TestClient(app)
    amount = 184_321
    response = client.post(
        "/api/v1/document-verification/assess",
        json={
            "program": "SNAP",
            "jurisdiction": "pa",
            "as_of_date": AS_OF.isoformat(),
            "verification_purpose": "gross_nonexempt_income",
            "case_stage": "recertification",
            "document_type": "paystub",
            "candidate_fields": {"gross_pay_cents": 250_000},
            "case_facts": {
                "income_source_changed": False,
                "prior_income_cents": 100_000,
                "current_income_cents": amount,
                **NO_INFORMATION_FLAGS,
            },
        },
    )
    client.close()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "CANDIDATE_FOUND_REQUIRES_REVIEW"
    assert body["case_fact_assessments"][0]["status"] == "VERIFICATION_TRIGGERED"
    assert "case_facts" not in body
    assert str(amount) not in response.text


@pytest.mark.parametrize(
    "payload",
    [
        {"prior_income_cents": -1},
        {"prior_income_cents": 1.5},
        {"income_source_changed": "false"},
        {"unrecognized_case_fact": True},
    ],
)
def test_case_facts_reject_invalid_or_unrecognized_values(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        DocumentEvidenceRecheckRequest(
            program="SNAP",
            jurisdiction="pa",
            as_of_date=AS_OF,
            verification_purpose="gross_nonexempt_income",
            case_stage="recertification",
            document_type="paystub",
            case_facts=payload,
        )
