from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ProofRequirementCategory = Literal[
    "income_verification",
    "identity_verification",
    "residence_verification",
    "abawd_work_requirement",
    "abawd_exemption",
    "utility_expense",
    "shelter_expense",
    "medical_expense",
    "dependent_care_expense",
    "child_support_expense",
    "citizenship_or_birth_record",
    "tax_document",
]

ProgramSufficiencyStatus = Literal[
    "SAT",
    "UNSAT",
    "NEEDS_REVIEW",
    "WAIVED_ELECTRONIC",
    "WAIVED_NOT_QUESTIONABLE",
    "DEDUCTION_DISALLOWED_NON_DENIAL",
]


class ProgramProofVerdict(BaseModel):
    program: str
    status: ProgramSufficiencyStatus
    citation: str
    evaluated_fields: list[str] = Field(default_factory=list)
    explanation: str
    violated_rule_ids: list[str] = Field(default_factory=list)


class AbductiveRecourseAction(BaseModel):
    """
    Minimal counterfactual ABox fact delta solved via OR-Tools CP-SAT (QF_LIA) optimization
    showing the exact minimum cure action that flips an UNSAT rule core to SAT.
    """

    variable_name: str
    current_value: int
    target_value: int
    signed_delta: int
    unit: str
    violated_rule_id: str
    citation: str
    surgical_rfi_instruction: str


class AbductiveRecoursePlan(BaseModel):
    feasible: bool
    solver_backend: str
    objective_l1_cost: int
    actions: list[AbductiveRecourseAction] = Field(default_factory=list)
    summary: str


class DocumentSufficiencyProof(BaseModel):
    overall_verdict: Literal["SAT", "UNSAT", "NEEDS_REVIEW"]
    solver_backend: str
    minimality_verified: bool
    gate_code: str | None = None
    document_age_days: int | None = None
    cure_window_days: int
    cure_citation: str
    per_program_verdicts: dict[str, ProgramProofVerdict] = Field(default_factory=dict)
    accepted_citations: list[str] = Field(default_factory=list)
    deficiency_traces: list[str] = Field(default_factory=list)
    unsat_core: list[str] = Field(default_factory=list)
    abductive_recourse: list[AbductiveRecourseAction] = Field(default_factory=list)
    field_verdict_map: dict[str, Literal["SAT", "UNSAT", "NEEDS_REVIEW"]] = Field(default_factory=dict)
