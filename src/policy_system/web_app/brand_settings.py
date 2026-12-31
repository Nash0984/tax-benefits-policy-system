"""Shared product identity, supported design tokens, and PostgreSQL brand settings."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Literal

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

if TYPE_CHECKING:
    import psycopg_pool

logger = logging.getLogger(__name__)

DirectionId = Literal["neutral", "jawn", "agency"]
PaletteId = Literal[
    "current", "public_service", "jawn_common", "civic_infrastructure", "harbor",
    "aps_civic", "aps_verifiable", "current_green", "neighbor", "operator",
    "canvas_editorial", "qc_dense", "qc_civic", "qc_serif", "qc_navy",
    "qc_mobile", "qc_contrast", "qc_ledger", "qc_plainsight", "qc_roles", "qc_triage",
]
Typography = Literal["system", "editorial"]
Treatment = Literal["standard", "comfortable", "compact", "ruled", "contrast", "ledger", "roles"]
AreaId = Literal["public", "analysis", "policy", "staff", "partners", "developer"]

AREAS: dict[str, str] = {
    "public": "Public tools",
    "analysis": "Analysis and calculation checks",
    "policy": "Policy research and editing",
    "staff": "Staff workspace",
    "partners": "Partner workspace",
    "developer": "Developer interfaces",
}
DIRECTION_LABELS = {
    "neutral": "Neutral public-service",
    "jawn": "JAWN-led",
    "agency": "Agency co-brand",
}

# Trusted source colors only. These are evidence-informed options, not adoption claims.
# name, action, hover, ink, muted, canvas, surface
PALETTES: dict[str, tuple[str, ...]] = {
    "current": ("Current application", "#26717a", "#205b63", "#1b1b1b", "#565c65",
                "#f7f4ec", "#fffefb"),
    "public_service": ("Public-service blue", "#005ea2", "#1a4480", "#1b1b1b", "#454545",
                       "#f0f0f0", "#ffffff"),
    "jawn_common": ("JAWN Common", "#0f6460", "#0b4b3f", "#1b1b1b", "#454545",
                    "#f0f0f0", "#ffffff"),
    "civic_infrastructure": ("Civic Infrastructure", "#1a3666", "#0f2044", "#0f2044",
                             "#4a6480", "#f2f4f8", "#ffffff"),
    "harbor": ("QC Harbor", "#075b5a", "#084947", "#19383a", "#405b5a",
               "#e6eee9", "#f7f5ef"),
    "aps_civic": ("APS Civic Delivery", "#17645f", "#124d49", "#1e3438", "#4c6261",
                  "#f1f5f1", "#ffffff"),
    "aps_verifiable": ("APS Verifiable Systems", "#005c70", "#10465a", "#172e3a",
                       "#405761", "#f2f6f7", "#ffffff"),
    "current_green": ("Green and Gold", "#276253", "#194a3e", "#253630", "#586c63",
                      "#edf2ee", "#fbfcf8"),
    "neighbor": ("The Neighbor", "#9b3a2a", "#5c4c40", "#3e322a", "#7a6555",
                 "#faf6f0", "#fffdf7"),
    "operator": ("The Operator", "#2d1e6e", "#1e1248", "#181530", "#5c5888",
                 "#f8f8fc", "#ffffff"),
    "canvas_editorial": ("Canvas Editorial", "#193d3b", "#123131", "#193d3b", "#404f46",
                         "#f3eedf", "#fffdf7"),
    "qc_dense": ("QC Casework Dense", "#07648d", "#074b69", "#1c1d1f", "#454545",
                 "#f1f3f6", "#ffffff"),
    "qc_civic": ("QC Civic Clear", "#005ea2", "#1a4480", "#1c1d1f", "#454545",
                 "#e7f2f5", "#ffffff"),
    "qc_serif": ("QC Dignity Serif", "#154c21", "#19311e", "#171716", "#5d5d52",
                 "#f5f5f0", "#ffffff"),
    "qc_navy": ("QC Federal Navy", "#1a4480", "#162e51", "#1c1d1f", "#454545",
                "#f5f6f7", "#ffffff"),
    "qc_mobile": ("QC Field Mobile", "#0f6460", "#0b4b3f", "#1c1d1f", "#454545",
                  "#e0f7f6", "#ffffff"),
    "qc_contrast": ("QC High Contrast", "#162e51", "#000000", "#000000", "#2e2e2e",
                    "#f0f0f0", "#ffffff"),
    "qc_ledger": ("QC Ledger", "#5942d2", "#3d2c9d", "#1b1b1b", "#5c5c5c",
                  "#f6f6f2", "#ffffff"),
    "qc_plainsight": ("QC Plainsight", "#216e1f", "#154c21", "#1b1b1b", "#5c5c5c",
                     "#f0f0f0", "#ffffff"),
    "qc_roles": ("QC Role Spectrum", "#4a50c4", "#3333a3", "#1c1d1f", "#454545",
                 "#f5f6f7", "#ffffff"),
    "qc_triage": ("QC Triage", "#0050d8", "#1a4480", "#1c1d1f", "#454545",
                  "#f1f3f6", "#ffffff"),
}


class BrandDirection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_name: str = Field(min_length=1, max_length=80)
    tagline: str = Field(min_length=1, max_length=160)
    agency_name: str = Field(default="", max_length=80)
    acronym: str = Field(default="", max_length=24)
    expanded_name: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=320)
    palette: PaletteId = "current"
    typography: Typography = "system"
    treatment: Treatment = "standard"

    @field_validator(
        "service_name", "tagline", "agency_name", "acronym", "expanded_name", "description",
    )
    @classmethod
    def plain_text(cls, value: str) -> str:
        if value != value.strip() or re.search(r"[<>\x00-\x1f\x7f]", value):
            raise ValueError("Use plain text without markup, control characters or outer spaces.")
        return value

    @model_validator(mode="after")
    def acronym_has_expansion(self) -> BrandDirection:
        if self.acronym or self.expanded_name or self.description:
            if not self.acronym or not self.expanded_name:
                raise ValueError(
                    "Provide both an acronym and its full name, "
                    "or leave all explanation fields blank.",
                )
            if self.acronym not in self.service_name:
                raise ValueError("The acronym must appear in the service name.")
        return self


class BrandDirections(BaseModel):
    model_config = ConfigDict(extra="forbid")

    neutral: BrandDirection = Field(default_factory=lambda: BrandDirection(
        service_name="Tax and Benefits Policy Navigator",
        tagline="Tax and benefit rules, with the source for every figure",
    ))
    jawn: BrandDirection = Field(default_factory=lambda: BrandDirection(
        service_name="JAWN",
        tagline="Tax and benefit rules, with sources",
        acronym="JAWN",
        expanded_name="Joint Access Welfare Network",
        palette="jawn_common",
    ))
    agency: BrandDirection = Field(default_factory=lambda: BrandDirection(
        service_name="Tax and Benefits Policy Navigator",
        tagline="Tax and benefit rules, with sources",
        palette="public_service",
    ))

    @model_validator(mode="after")
    def agency_name_only_on_cobrand(self) -> BrandDirections:
        if self.neutral.agency_name or self.jawn.agency_name:
            raise ValueError("Only the agency co-brand direction can include an agency name.")
        return self


class AreaBrand(BaseModel):
    model_config = ConfigDict(extra="forbid")

    direction: DirectionId = "neutral"
    show_jawn_wordmark: bool = True
    palette: PaletteId | None = None
    typography: Typography | None = None
    treatment: Treatment | None = None


class BrandComposition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    public: AreaBrand = Field(default_factory=AreaBrand)
    analysis: AreaBrand = Field(default_factory=AreaBrand)
    policy: AreaBrand = Field(default_factory=AreaBrand)
    staff: AreaBrand = Field(default_factory=AreaBrand)
    partners: AreaBrand = Field(default_factory=AreaBrand)
    developer: AreaBrand = Field(default_factory=AreaBrand)


class BrandConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    directions: BrandDirections = Field(default_factory=BrandDirections)
    composition: BrandComposition = Field(default_factory=BrandComposition)
    revision: int = Field(default=0, strict=True, ge=0)

    def for_area(self, area: str) -> BrandDirection:
        assignment: AreaBrand = getattr(self.composition, area)
        saved: BrandDirection = getattr(self.directions, assignment.direction)
        return saved.model_copy(update=assignment.model_dump(
            exclude={"direction", "show_jawn_wordmark"}, exclude_none=True,
        ))


def area_for_path(path: str) -> str:
    if path in {"/analysis", "/documents-and-income", "/document-scan", "/documents",
                "/pay-conversion", "/cliffs", "/notices",
                "/proration", "/denial-proof", "/pre-issuance", "/property-relief"}:
        return "analysis"
    if path in {"/navigator", "/glossary", "/rule-map", "/studio", "/studio/imported-sources",
                "/understand-policy", "/maintain-policy"}:
        return "policy"
    if path.startswith("/staff/") or path in {"/case-review", "/review-queue"}:
        return "staff"
    if path == "/partner-certifications":
        return "partners"
    if path in {"/staff", "/partners", "/developer"}:
        return path[1:]
    return "public"


class PostgresBrandStore:
    """Reads and saves the one brand settings row. Takes a connection or a connection pool."""

    def __init__(
        self, conn: psycopg.Connection[Any] | psycopg_pool.ConnectionPool[Any],
    ) -> None:
        self._conn = conn

    @contextmanager
    def _connection(self) -> Iterator[psycopg.Connection[Any]]:
        source: Any = self._conn
        if callable(getattr(source, "connection", None)) and not hasattr(source, "cursor"):
            with source.connection() as pooled:
                yield pooled
        else:
            yield source

    def read(self) -> BrandConfiguration:
        with self._connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT configuration, revision FROM product_brand_settings WHERE id = 1")
            row = cur.fetchone()
        if row is None:
            return BrandConfiguration()
        return BrandConfiguration.model_validate({**row[0], "revision": row[1]})

    def save(self, config: BrandConfiguration) -> BrandConfiguration:
        data = Jsonb(config.model_dump(mode="json", exclude={"revision"}))
        with self._connection() as conn, conn.cursor() as cur:
            if config.revision == 0:
                cur.execute(
                    """INSERT INTO product_brand_settings (id, configuration, revision)
                       VALUES (1, %s, 1) ON CONFLICT (id) DO NOTHING RETURNING revision""",
                    (data,),
                )
            else:
                cur.execute(
                    """UPDATE product_brand_settings
                       SET configuration = %s, revision = revision + 1
                       WHERE id = 1 AND revision = %s RETURNING revision""",
                    (data, config.revision),
                )
            row = cur.fetchone()
        if row is None:
            raise HTTPException(409, "Brand settings changed. Reload before saving again.")
        return config.model_copy(update={"revision": row[0]})


def read_brand_configuration(repo: Any) -> BrandConfiguration:
    """Seed development is explicitly read-only; PostgreSQL failures are not hidden."""
    brand_store = getattr(repo, "brand_store", None)
    store: PostgresBrandStore | None = brand_store() if callable(brand_store) else None
    if store is None:
        return BrandConfiguration()
    try:
        return store.read()
    except (psycopg.Error, ValueError) as exc:
        logger.error("brand_settings_read_failed", extra={"operation": "read_brand_settings"})
        raise HTTPException(
            503, "Brand settings are unavailable. Check storage and migration 014.",
        ) from exc


def brand_token_css() -> str:
    """All CSS comes from this closed registry, never from administrator input."""
    blocks = []
    for key, (_, primary, hover, ink, muted, bg, surface) in PALETTES.items():
        blocks.append(
            f'[data-brand-palette="{key}"]{{'
            f"--primary:{primary};--primary-dark:{hover};--primary-darker:{hover};"
            f"--ink:{ink};--ink-muted:{muted};--bg:{bg};--surface:{surface};"
            f"--bg-alt:{surface};--surface-muted:{bg};"
            "--header-hint:#ffffff;--focus:#005ea2;}"
        )
    return "\n".join(blocks)
