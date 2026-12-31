"""Typed contracts for locally published rules inside the shared evaluator."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

SymbolName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,119}$")]
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
ScalarSort = Literal["Bool", "Int", "Real"]


class PublishedRuleFact(BaseModel):
    """An explicit program-unit fact; unknown values are absent, never zero."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sort: ScalarSort
    unit: str = Field(min_length=1, max_length=80)
    household_unit: str = Field(min_length=1, max_length=120)
    period_start: date
    period_end: date
    member_ids: list[str] = Field(min_length=1, max_length=100)
    value: StrictBool | StrictInt | str

    @model_validator(mode="after")
    def validate_value_and_period(self) -> Self:
        if self.period_end <= self.period_start:
            raise ValueError("Fact periods must be nonempty half-open intervals.")
        if len(set(self.member_ids)) != len(self.member_ids):
            raise ValueError("A fact household unit cannot repeat a member.")
        if self.sort == "Bool" and type(self.value) is not bool:
            raise ValueError("A Bool fact requires a Boolean value.")
        if self.sort == "Int" and type(self.value) is not int:
            raise ValueError("An Int fact requires an integer value.")
        if self.sort == "Real" and (
            not isinstance(self.value, str)
            or re.fullmatch(r"-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,12})?", self.value)
            is None
        ):
            raise ValueError("A Real fact requires a bounded exact decimal string.")
        if isinstance(self.value, int) and not -(2**63) <= self.value < 2**63:
            raise ValueError("Integer facts must fit a signed 64-bit value.")
        return self


class PublishedRuleBinding(BaseModel):
    """No symbol aliases or household-unit assumptions are inferred at runtime."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    symbol: SymbolName
    sort: ScalarSort
    unit: str = Field(min_length=1, max_length=80)
    source: Literal["program_fact", "case_fact", "parameter"]
    fact_key: str | None = Field(default=None, min_length=1, max_length=120)
    household_unit: str | None = Field(default=None, min_length=1, max_length=120)
    period_start: date | None = None
    period_end: date | None = None
    parameter_key: str | None = Field(default=None, min_length=1, max_length=120)
    parameter_dimension: str | None = Field(default=None, min_length=1, max_length=120)

    @model_validator(mode="after")
    def validate_source_contract(self) -> Self:
        if self.source == "parameter":
            if not self.parameter_key or not self.parameter_dimension:
                raise ValueError("Parameter bindings require an exact key and dimension.")
            if any(
                value is not None
                for value in (
                    self.fact_key, self.household_unit, self.period_start, self.period_end,
                )
            ):
                raise ValueError("Parameter bindings cannot contain household fact selectors.")
        else:
            if not self.fact_key:
                raise ValueError("Fact bindings require an explicit fact key.")
            if self.parameter_key or self.parameter_dimension:
                raise ValueError("Fact bindings cannot contain parameter selectors.")
            if self.source == "program_fact":
                if (
                    not self.household_unit
                    or self.period_start is None
                    or self.period_end is None
                    or self.period_end <= self.period_start
                ):
                    raise ValueError("Program facts require an explicit household unit and period.")
            elif any(
                value is not None
                for value in (self.household_unit, self.period_start, self.period_end)
            ):
                raise ValueError("Case-wide scalar facts cannot select a program household unit.")
        return self


class PublishedRuleAuthorityEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(min_length=1, max_length=2048)
    quote: str = Field(min_length=1, max_length=50_000)
    retrieved_text_digest: Digest


class PublishedRuleRecord(BaseModel):
    """An operative local revision, never an upstream approval/status claim."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    local_revision_id: str = Field(min_length=1, max_length=120)
    publication_id: str = Field(min_length=1, max_length=120)
    rule_id: str = Field(min_length=1, max_length=200)
    version: int = Field(strict=True, ge=1)
    program_code: str = Field(min_length=1, max_length=120)
    jurisdiction_code: str = Field(min_length=2, max_length=40)
    calculation_program: str | None = Field(default=None, min_length=1, max_length=200)
    source_repository: str = Field(min_length=1, max_length=200)
    source_record_id: str = Field(min_length=1, max_length=512)
    source_collection: Literal[
        "registered", "alternate_rules", "legacy_axioms", "formal_adapter",
    ]
    source_revision: str = Field(pattern=r"^[0-9a-f]{40,64}$")
    source_digest: Digest
    source_owner_product: str = Field(pattern=r"^jawn_[a-z0-9_]+$")
    source_expression: str = Field(min_length=1, max_length=32_000)
    executable_expression: str = Field(min_length=1, max_length=32_000)
    transformation_explanation: str = Field(min_length=1, max_length=20_000)
    bindings: list[PublishedRuleBinding] = Field(max_length=128)
    effective_from: date
    effective_to: date | None = None
    recorded_from: AwareDatetime
    recorded_to: AwareDatetime | None = None
    citations: list[str] = Field(min_length=1, max_length=100)
    authority_source_urls: list[str] = Field(min_length=1, max_length=100)
    authority_evidence_digest: Digest
    authority_evidence: list[PublishedRuleAuthorityEvidence] = Field(default_factory=list, max_length=10)
    approved_by: str = Field(min_length=1, max_length=255)
    approved_at: AwareDatetime

    @field_validator("authority_source_urls")
    @classmethod
    def require_https_authority(cls, values: list[str]) -> list[str]:
        from urllib.parse import urlsplit

        for value in values:
            parsed = urlsplit(value)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username:
                raise ValueError("Authority sources must be HTTPS URLs without credentials.")
        return values

    @model_validator(mode="after")
    def validate_revision(self) -> Self:
        if self.effective_to is not None and self.effective_to <= self.effective_from:
            raise ValueError("Rule effective periods must be nonempty.")
        if self.recorded_to is not None and self.recorded_to <= self.recorded_from:
            raise ValueError("Rule recorded periods must be nonempty.")
        if self.approved_at > self.recorded_from:
            raise ValueError("A publication cannot precede its approval.")
        if len({binding.symbol for binding in self.bindings}) != len(self.bindings):
            raise ValueError("Rule symbols cannot have colliding declarations.")
        return self


class PublishedRuleParameterTrace(BaseModel):
    symbol: str
    parameter_id: str
    parameter_key: str
    dimension: str
    unit: str
    effective_from: date
    effective_to: date | None
    citation: str
    quote_sha256: str


PublishedRuleCheckStatus = Literal[
    "SAT",
    "UNMET_CONDITION",
    "MISSING_FACT",
    "MISSING_PARAMETER",
    "INVALID_BINDING",
    "UNSUPPORTED_EXPRESSION",
    "RULE_CONFLICT",
    "UNKNOWN",
    "TIMEOUT",
    "OPERATIONAL_ERROR",
]


class PublishedRuleCheck(BaseModel):
    local_revision_id: str
    publication_id: str
    rule_id: str
    version: int
    program_code: str
    calculation_program: str | None
    status: PublishedRuleCheckStatus
    solver_outcome: Literal["SAT", "UNSAT", "UNKNOWN", "NOT_RUN", "ERROR"] = "NOT_RUN"
    complete_eligibility_proof: Literal[False] = False
    missing_facts: list[str] = Field(default_factory=list)
    missing_parameters: list[str] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    source_revision: str
    source_digest: str
    parameters: list[PublishedRuleParameterTrace] = Field(default_factory=list)
    explanation: str


class PublishedRuleEvaluation(BaseModel):
    """A rule check is not a benefit amount or proof of full program coverage."""

    status: Literal["NO_PUBLISHED_RULES", "CHECKED", "INCOMPLETE", "UNAVAILABLE"]
    imported_source_records: int
    imported_source_representations: int
    source_representation_counts: dict[str, int] = Field(default_factory=dict)
    published_rule_count: int
    executed_rule_count: int
    policy_date: date
    recorded_at: AwareDatetime
    checks: list[PublishedRuleCheck] = Field(default_factory=list)
    complete_eligibility_proof: Literal[False] = False
    explanation: str


def exact_scalar(sort: ScalarSort, value: object) -> bool:
    """Validate without bool/int coercion or binary floating-point policy values."""
    if sort == "Bool":
        return type(value) is bool
    if sort == "Int":
        return type(value) is int and -(2**63) <= value < 2**63
    if sort == "Real":
        return (
            isinstance(value, str)
            and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,12})?", value)
            is not None
            and Decimal(value).is_finite()
        )
    return False
