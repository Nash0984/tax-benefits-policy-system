"""Platform-owner brand editing and public, non-personal presentation settings."""

from __future__ import annotations

import logging
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from policy_system.branding import (
    AREAS,
    DIRECTION_LABELS,
    PALETTES,
    BrandConfiguration,
    PostgresBrandStore,
    brand_token_css,
    read_brand_configuration,
)
from policy_system.staff_auth import (
    StaffPrincipal,
    can_publish_policy,
    require_staff_principal,
)
from policy_system.ui_pages import render_ui_page

router = APIRouter()
logger = logging.getLogger(__name__)


def require_brand_admin(
    principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
) -> StaffPrincipal:
    if not can_publish_policy(principal):
        raise HTTPException(
            403, "Brand settings require Owner access in the platform-owner organization.",
        )
    return principal


def configuration_for_request(request: Request) -> BrandConfiguration:
    return read_brand_configuration(request.app.state.service_provider()._repo)


@router.get("/admin/brand-options", response_class=HTMLResponse)
def brand_options_page(request: Request) -> HTMLResponse:
    # Like staff sign-in, this shell contains no editor or protected configuration.
    return render_ui_page(
        "brand_options.html", "/admin/brand-options",
        branding=configuration_for_request(request),
        repo=request.app.state.service_provider()._repo,
    )


@router.get("/static/brand-tokens.css")
def brand_tokens() -> Response:
    return Response(brand_token_css(), media_type="text/css")


@router.get("/api/v1/branding")
def public_branding(request: Request) -> BrandConfiguration:
    return configuration_for_request(request)


@router.get("/api/v1/admin/branding")
def admin_branding(
    request: Request,
    principal: Annotated[StaffPrincipal, Depends(require_brand_admin)],
) -> dict[str, Any]:
    repo = request.app.state.service_provider()._repo
    return {
        "configuration": read_brand_configuration(repo),
        "persistent": repo.brand_store() is not None,
        "areas": AREAS,
        "directions": DIRECTION_LABELS,
        "palettes": {key: values[0] for key, values in PALETTES.items()},
        "typographies": {"system": "System sans-serif", "editorial": "Georgia headings"},
        "treatments": {
            "standard": "Standard", "comfortable": "Comfortable",
            "compact": "Compact staff rows", "ruled": "Stronger section rules",
            "contrast": "Stronger control outlines", "ledger": "Ledger-style numbers",
            "roles": "Emphasized product-area labels",
        },
    }


@router.put("/api/v1/admin/branding", response_model=BrandConfiguration)
def save_branding(
    request: Request,
    payload: BrandConfiguration,
    principal: Annotated[StaffPrincipal, Depends(require_brand_admin)],
) -> BrandConfiguration:
    store: PostgresBrandStore | None = request.app.state.service_provider()._repo.brand_store()
    if store is None:
        raise HTTPException(
            503, "Brand editing requires PostgreSQL storage. SQL-seed development is read-only.",
        )
    try:
        return store.save(payload)
    except psycopg.Error as exc:
        logger.error("brand_settings_save_failed", extra={"operation": "save_brand_settings"})
        raise HTTPException(
            503, "Brand settings could not be saved. Check storage and migration 005.",
        ) from exc
