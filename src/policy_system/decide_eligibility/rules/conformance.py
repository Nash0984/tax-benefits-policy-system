from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class YamlFloatForbiddenError(ValueError):
    """Raised when a statutory conformance vector contains an unquoted IEEE-754 float."""


class NoFloatSafeLoader(yaml.SafeLoader):
    pass


def _reject_yaml_float(loader: yaml.Loader, node: yaml.Node) -> Any:
    raise YamlFloatForbiddenError(
        f"Unquoted floating-point literal '{node.value}' is forbidden in conformance vectors; "
        "use exact integer cents or basis points."
    )


NoFloatSafeLoader.add_constructor("tag:yaml.org,2002:float", _reject_yaml_float)


class ConformanceVector(BaseModel):
    id: str
    program: str
    jurisdiction: str
    as_of_date: date
    citation: str
    description: str
    inputs: dict[str, Any]
    expected: dict[str, Any]


class VectorAuditResult(BaseModel):
    vector_id: str
    passed: bool
    discrepancies: list[str] = Field(default_factory=list)


def load_conformance_vectors(yaml_path: Path) -> list[ConformanceVector]:
    raw = yaml.load(yaml_path.read_text(encoding="utf-8"), Loader=NoFloatSafeLoader)
    items = raw.get("vectors", []) if isinstance(raw, dict) else raw
    return [ConformanceVector(**item) for item in items]


def audit_vector_against_evaluator(
    vec: ConformanceVector,
    actual: dict[str, Any],
) -> VectorAuditResult:
    discrepancies: list[str] = []
    for key, exp_val in vec.expected.items():
        if key not in actual:
            discrepancies.append(f"Missing expected output key '{key}' (expected {exp_val!r}).")
            continue
        act_val = actual[key]
        if act_val != exp_val:
            discrepancies.append(f"Field '{key}': expected {exp_val!r}, got {act_val!r}.")
    return VectorAuditResult(
        vector_id=vec.id,
        passed=len(discrepancies) == 0,
        discrepancies=discrepancies,
    )
