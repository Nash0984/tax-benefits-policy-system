"""Platform-owner brand editing and public, non-personal presentation settings."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import HTMLResponse

from policy_system.interfaces.brand_settings import (
    AREAS,
    DIRECTION_LABELS,
    PALETTES,
    BrandConfiguration,
    PostgresBrandStore,
    brand_token_css,
    read_brand_configuration,
)
from policy_system.interfaces.site_pages import (
    build_page_environment,
    build_site_shell,
    render_site_page,
)
from policy_system.work_a_case.staff_principal import (
    StaffPrincipal,
    can_publish_policy,
    require_staff_principal,
)

logger = logging.getLogger(__name__)
NO_STORE = "no-store, private"


def require_brand_admin(
    principal: Annotated[StaffPrincipal, Depends(require_staff_principal)],
) -> StaffPrincipal:
    if not can_publish_policy(principal):
        raise HTTPException(
            403, "Brand settings require Owner access in the platform-owner organization.",
        )
    return principal


def create_brand_router(service_provider: Callable[[], Any]) -> APIRouter:
    router = APIRouter()
    env = build_page_environment()

    def repo() -> Any:
        return service_provider()._repo

    @router.get("/admin/brand-options", response_class=HTMLResponse)
    def brand_options_page() -> HTMLResponse:
        # Like staff sign-in, this shell contains no editor or protected configuration.
        repository = repo()
        branding = read_brand_configuration(repository)
        response = render_site_page(
            env, "brand_options.html",
            {"site": build_site_shell(repository, "/admin/brand-options", branding=branding)},
            repo=repository, active_path="/admin/brand-options", branding=branding,
        )
        response.headers["Cache-Control"] = NO_STORE
        return response

    @router.get("/static/brand-tokens.css")
    def brand_tokens() -> Response:
        return Response(brand_token_css(), media_type="text/css")

    @router.get("/api/v1/branding")
    def public_branding(response: Response) -> BrandConfiguration:
        response.headers["Cache-Control"] = NO_STORE
        return read_brand_configuration(repo())

    @router.get("/api/v1/admin/branding")
    def admin_branding(
        response: Response,
        principal: Annotated[StaffPrincipal, Depends(require_brand_admin)],
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = NO_STORE
        repository = repo()
        return {
            "configuration": read_brand_configuration(repository),
            "persistent": repository.brand_store() is not None,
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
        response: Response,
        payload: BrandConfiguration,
        principal: Annotated[StaffPrincipal, Depends(require_brand_admin)],
    ) -> BrandConfiguration:
        response.headers["Cache-Control"] = NO_STORE
        store: PostgresBrandStore | None = repo().brand_store()
        if store is None:
            raise HTTPException(
                503,
                "Brand editing requires PostgreSQL storage. SQL-seed development is read-only.",
            )
        try:
            return store.save(payload)
        except psycopg.Error as exc:
            logger.error(
                "brand_settings_save_failed", extra={"operation": "save_brand_settings"},
            )
            raise HTTPException(
                503, "Brand settings could not be saved. Check storage and migration 014.",
            ) from exc

    return router
