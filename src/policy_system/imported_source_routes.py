"""Owner-authorized source comparison; no policy publication or storage writes."""

from __future__ import annotations

import logging
from threading import Lock
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from policy_system.branding import read_brand_configuration
from policy_system.imported_policy_sources import (
    compare_imports,
    comparison_scope,
    imported_rules,
)
from policy_system.policy_source_repository import GitHubRepositoryReader
from policy_system.source_evidence import ApprovedSourceRetriever, load_approved_source_hosts
from policy_system.staff_auth import (
    StaffPrincipal,
    can_publish_policy,
    require_staff_principal,
)
from policy_system.ui_pages import render_ui_page

router = APIRouter()
logger = logging.getLogger(__name__)
_comparison_lock = Lock()

RepositoryName = Annotated[
    str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", max_length=201),
]


class SourceComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    replacement_repositories: list[RepositoryName] = Field(default_factory=list, max_length=10)

    @field_validator("replacement_repositories")
    @classmethod
    def validate_repositories(cls, values: list[str]) -> list[str]:
        if any(part in {".", ".."} for value in values for part in value.split("/")):
            raise ValueError("Use repository names in owner/repository form.")
        return list(dict.fromkeys(values))


def require_source_owner(
    principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
) -> StaffPrincipal:
    if not can_publish_policy(principal):
        raise HTTPException(
            403, "Source comparison requires Owner access in the platform-owner organization.",
        )
    return principal


@router.get("/studio/imported-sources", response_class=HTMLResponse)
def source_comparison_page(request: Request) -> HTMLResponse:
    # The public shell permits sign-in but contains no private repository evidence.
    return render_ui_page(
        "source_comparison.html", "/studio/imported-sources",
        branding=read_brand_configuration(request.app.state.service_provider()._repo),
        repo=request.app.state.service_provider()._repo,
    )


@router.get("/api/v1/studio/imported-sources")
def source_comparison_scope(
    principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
) -> dict[str, Any]:
    return comparison_scope(imported_rules())


@router.post("/api/v1/studio/imported-sources")
def run_source_comparison(
    request: Request,
    principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    options: Annotated[SourceComparisonRequest | None, Body()] = None,
) -> dict[str, Any]:
    if not _comparison_lock.acquire(blocking=False):
        raise HTTPException(
            429, "A source comparison is already running. Try again after it finishes.",
        )
    try:
        report = compare_imports(
            imported_rules(), GitHubRepositoryReader(),
            authority_reader=ApprovedSourceRetriever(
                allowed_hosts=load_approved_source_hosts(
                    request.app.state.service_provider()._repo
                ),
            ),
            replacement_repositories=options.replacement_repositories if options else None,
        )
        logger.info("imported_policy_comparison_completed", extra={"counts": report["counts"]})
        return report
    except (ValueError, TypeError, KeyError, RecursionError):
        logger.error("imported_policy_comparison_invalid_packaged_records")
        raise HTTPException(503, "Packaged import metadata could not be read completely.") from None
    finally:
        _comparison_lock.release()
