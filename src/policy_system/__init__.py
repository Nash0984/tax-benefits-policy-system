"""Tax and Benefits Policy Navigator: bi-temporal policy manual and Rules-as-Code engine."""

from __future__ import annotations

__version__ = "2.0.0"

from policy_system.evaluator import DwellingAndCaseFacts, MultiProgramEvaluator
from policy_system.repository import (
    ParameterRecord,
    PolicyChapterRecord,
    PolicyRepository,
    PolicyRepositoryProtocol,
    verify_parameter_against_quote,
)
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import DEFAULT_CLAUDE_MODEL, PolicySystemSettings, load_settings
from policy_system.units import LegalUnitPartition, PersonFact, partition_household_units

__all__ = [
    "DEFAULT_CLAUDE_MODEL",
    "DwellingAndCaseFacts",
    "LegalUnitPartition",
    "MultiProgramEvaluator",
    "ParameterRecord",
    "PersonFact",
    "PolicyChapterRecord",
    "PolicyRepository",
    "PolicyRepositoryProtocol",
    "PolicySystemSettings",
    "SeedSqlMemoryRepository",
    "__version__",
    "load_settings",
    "partition_household_units",
    "verify_parameter_against_quote",
]
