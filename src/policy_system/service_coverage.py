"""Public inventory of dated policy records and the limits of document checks."""

from __future__ import annotations

import logging
from datetime import date
from typing import Annotated

import psycopg
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from policy_system.document_verification import is_integrity_checked_document_rule
from policy_system.repository import PolicyRepositoryProtocol

router = APIRouter()
logger = logging.getLogger(__name__)


class LocationCoverage(BaseModel):
    code: str
    name: str
    level: str
    active_chapter_count: int
    verified_evidence_rule_count: int
    unverified_evidence_rule_count: int
    evidence_scope_notes: list[str]


class ProgramCoverage(BaseModel):
    program: str
    locations: list[LocationCoverage]


class ServiceCoverage(BaseModel):
    as_of_date: date
    programs: list[ProgramCoverage]


def build_service_coverage(
    repo: PolicyRepositoryProtocol, as_of: date,
) -> ServiceCoverage:
    jurisdictions = {item.code: item for item in repo.list_jurisdictions()}
    active_rules = repo.list_active_document_verification_rules(as_of)
    scopes: dict[tuple[str, str], int] = {}
    for chapter in repo.list_chapter_versions():
        if chapter.effective_from <= as_of and (
            chapter.effective_to is None or as_of < chapter.effective_to
        ):
            key = (chapter.program, chapter.jurisdiction_code)
            scopes[key] = scopes.get(key, 0) + 1

    programs: dict[str, list[LocationCoverage]] = {}
    for (program, code), chapter_count in sorted(scopes.items()):
        location = jurisdictions.get(code)
        if location is None:
            raise ValueError("An active policy scope has no jurisdiction record.")
        chain: set[str] = set()
        current: str | None = code
        while current is not None:
            if current in chain or current not in jurisdictions:
                raise ValueError("The policy scope has invalid jurisdiction ancestry.")
            chain.add(current)
            current = jurisdictions[current].parent_code
        rules = [
            rule for rule in active_rules
            if rule.program == program and rule.jurisdiction_code in chain
        ]
        verified = [rule for rule in rules if is_integrity_checked_document_rule(rule)]
        notes: set[str] = set()
        for rule in verified:
            for note_key in ("source_scope", "source_boundary"):
                note = rule.rule_definition.get(note_key)
                if isinstance(note, str) and note.strip():
                    notes.add(note)
        programs.setdefault(program, []).append(LocationCoverage(
            code=code,
            name=location.name,
            level=location.level,
            active_chapter_count=chapter_count,
            verified_evidence_rule_count=len(verified),
            unverified_evidence_rule_count=len(rules) - len(verified),
            evidence_scope_notes=sorted(notes),
        ))
    return ServiceCoverage(
        as_of_date=as_of,
        programs=[
            ProgramCoverage(program=program, locations=locations)
            for program, locations in programs.items()
        ],
    )


@router.get("/api/v1/service-coverage", response_model=ServiceCoverage)
def service_coverage(
    request: Request, as_of: Annotated[date, Query()],
) -> ServiceCoverage:
    service = request.app.state.service_provider()
    try:
        return build_service_coverage(service._repo, as_of)
    except (ValueError, psycopg.Error) as exc:
        logger.error(
            "service_coverage_unavailable",
            extra={"operation": "read_service_coverage", "reason": type(exc).__name__},
        )
        raise HTTPException(
            503, "Coverage could not be established from the stored policy records.",
        ) from exc
