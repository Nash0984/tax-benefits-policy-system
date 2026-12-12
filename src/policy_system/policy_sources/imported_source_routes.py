"""Owner-only comparison of imported policy records with their source repositories.

Nothing here publishes policy or writes to storage. The page shell is public and holds no
private repository evidence; the comparison data needs the Owner.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date
from threading import Lock
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from policy_system.persistence.published_rules_repository import (
    PublishedRulesRepositoryProtocol,
)
from policy_system.policy_sources.github_source_repository import GitHubRepositoryReader
from policy_system.policy_sources.imported_rule_comparison import (
    compare_imports,
    comparison_scope,
    imported_rules,
)
from policy_system.policy_sources.source_evidence import (
    ApprovedSourceRetriever,
    load_approved_source_hosts,
)
from policy_system.security.staff_principal import (
    StaffPrincipal,
    can_publish_policy,
    require_staff_principal,
)

if TYPE_CHECKING:
    from policy_system.interfaces.policy_service import PolicyService

logger = logging.getLogger(__name__)
_comparison_lock = Lock()
PRIVATE_NO_STORE = "no-store, private"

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


def mark_private_no_store(response: Response) -> None:
    """Owner data must not be kept by browsers or shared caches."""
    response.headers["Cache-Control"] = PRIVATE_NO_STORE


def require_source_owner(
    principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
) -> StaffPrincipal:
    if not can_publish_policy(principal):
        raise HTTPException(
            403, "Source comparison requires Owner access in the platform-owner organization.",
        )
    return principal


def create_imported_source_router(
    service_provider: Callable[[], PolicyService],
    render_page: Callable[[str, dict[str, Any]], HTMLResponse],
) -> APIRouter:
    """Build the comparison page and its two Owner-only API routes."""
    router = APIRouter()

    def source_host_repository() -> PublishedRulesRepositoryProtocol:
        repo = service_provider()._repo
        if not isinstance(repo, PublishedRulesRepositoryProtocol):
            raise HTTPException(503, "The approved source-host list is not available.")
        return repo

    @router.get("/studio/imported-sources", response_class=HTMLResponse)
    def source_comparison_page(
        request: Request,
        jurisdiction: str = Query("pa"),
        as_of: date = Query(date(2026, 11, 29)),
    ) -> HTMLResponse:
        # The public shell allows sign-in but contains no private repository evidence.
        from policy_system.interfaces.web_ui_helpers import _base_template_context

        context = _base_template_context(
            service_provider(), "studio", jurisdiction, as_of, "policy_editor", request=request,
        )
        return render_page("imported_sources.html", context)

    @router.get(
        "/api/v1/studio/imported-sources",
        dependencies=[Depends(mark_private_no_store)],
    )
    def source_comparison_scope(
        principal: Annotated[StaffPrincipal, Depends(require_source_owner)],
    ) -> dict[str, Any]:
        return comparison_scope(imported_rules())

    @router.post(
        "/api/v1/studio/imported-sources",
        dependencies=[Depends(mark_private_no_store)],
    )
    def run_source_comparison(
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
                    allowed_hosts=load_approved_source_hosts(source_host_repository()),
                ),
                replacement_repositories=options.replacement_repositories if options else None,
            )
            logger.info("imported_policy_comparison_completed", extra={"counts": report["counts"]})
            return report
        except (ValueError, TypeError, KeyError, RecursionError):
            logger.error("imported_policy_comparison_invalid_packaged_records")
            raise HTTPException(
                503, "Packaged import metadata could not be read completely.",
            ) from None
        finally:
            _comparison_lock.release()

    return router
