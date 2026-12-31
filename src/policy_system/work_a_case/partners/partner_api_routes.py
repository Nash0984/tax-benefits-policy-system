"""JSON API for partner organizations, partner certifications and agency review.

Paths and methods match GitHub main, so existing clients keep working. The partner page
and its one-month form stay in ``work_a_case/web_ui_staff_routes.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from policy_system.decide_eligibility.rules.work_requirement_hours import (
    Program,
    assess_work_requirement_hours_for_jurisdictions,
)
from policy_system.work_a_case.partners.certification_records import (
    CertificationCorrection,
    CertificationReview,
    CertificationSubmission,
    PartnerOrganizationRequest,
    PartnerRecordConflict,
    PostgresPartnerStore,
    UnsupportedPartnerJurisdiction,
)
from policy_system.work_a_case.staff_principal import StaffPrincipal, require_staff_principal

WORK_REQUIREMENT_PROGRAMS: tuple[Program, ...] = ("SNAP", "Medicaid")
STORAGE_UNAVAILABLE = (
    "Partner records require the configured PostgreSQL database with migration "
    "005_partner_certifications.sql applied."
)


class PartnerStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["active", "suspended"]
    basis: str = Field(min_length=1, max_length=2000)


class PartnerHoldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    held: bool


def _call(action: Callable[..., Any], *args: Any) -> Any:
    try:
        return action(*args)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except PartnerRecordConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except UnsupportedPartnerJurisdiction as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except psycopg.Error as exc:
        raise HTTPException(
            status_code=503,
            detail="Partner storage is unavailable. " + STORAGE_UNAVAILABLE,
        ) from exc


def partner_store(request: Request) -> PostgresPartnerStore:
    """The PostgreSQL partner store, or 503 when the app runs on the seed repository."""
    repo = request.app.state.service_provider()._repo
    store_factory = getattr(repo, "partner_store", None)
    store = store_factory() if callable(store_factory) else None
    if not isinstance(store, PostgresPartnerStore):
        raise HTTPException(status_code=503, detail=STORAGE_UNAVAILABLE)
    return store


router = APIRouter()
Principal = Annotated[StaffPrincipal, Depends(require_staff_principal)]
Store = Annotated[PostgresPartnerStore, Depends(partner_store)]


@router.get("/api/v1/partners/organizations")
def organizations(principal: Principal, store: Store) -> Any:
    return _call(store.organizations, principal)


@router.post("/api/v1/partners/organizations", status_code=201)
def register_organization(
    principal: Principal, store: Store, payload: PartnerOrganizationRequest
) -> Any:
    return _call(store.register, principal, payload)


@router.post("/api/v1/partners/organizations/{partner_org_id}/status")
def organization_status(
    partner_org_id: str, principal: Principal, store: Store, payload: PartnerStatusRequest
) -> Any:
    return _call(store.set_status, principal, partner_org_id, payload.status, payload.basis)


@router.get("/api/v1/partners/certifications")
def certifications(principal: Principal, store: Store) -> Any:
    return _call(store.certifications, principal)


@router.post("/api/v1/partners/certifications", status_code=201)
def submit(principal: Principal, store: Store, payload: CertificationSubmission) -> Any:
    return _call(store.submit, principal, payload)


@router.put("/api/v1/partners/certifications/{certification_id}")
def correct(
    certification_id: UUID, principal: Principal, store: Store,
    payload: CertificationCorrection,
) -> Any:
    return _call(store.correct, principal, certification_id, payload)


@router.post("/api/v1/partners/certifications/{certification_id}/review")
def review(
    certification_id: UUID, principal: Principal, store: Store, payload: CertificationReview
) -> Any:
    return _call(store.review, principal, certification_id, payload)


@router.post("/api/v1/partners/certifications/{certification_id}/hold")
def hold(
    certification_id: UUID, principal: Principal, store: Store, payload: PartnerHoldRequest
) -> Any:
    return _call(store.set_hold, principal, certification_id, payload.held)


@router.get("/api/v1/partners/cases/{case_reference}/work-requirement")
def work_requirement(
    request: Request,
    principal: Principal,
    store: Store,
    case_reference: Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,100}$")],
    month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")],
) -> Any:
    """Count only approved certifications toward each program's monthly hours rule."""
    records = _call(store.approved_activity, principal, case_reference)
    repo = request.app.state.service_provider()._repo
    return {
        "case_reference": case_reference,
        "month": month,
        "results": [
            assess_work_requirement_hours_for_jurisdictions(
                repo, program, month, records
            ).model_dump()
            for program in WORK_REQUIREMENT_PROGRAMS
        ],
    }
