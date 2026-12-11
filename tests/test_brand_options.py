"""Exercise shared branding with real PostgreSQL and the application's actual route renderer."""

from __future__ import annotations

import getpass
import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.branding import (
    PALETTES,
    AreaBrand,
    BrandConfiguration,
    BrandDirection,
    PostgresBrandStore,
    area_for_path,
    brand_token_css,
    read_brand_configuration,
)
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.staff_auth import StaffPrincipal, require_staff_principal
from policy_system.tool_directory import load_tool_directory
from policy_system.ui_pages import render_ui_page

TOOL_CARDS = list(load_tool_directory(SeedSqlMemoryRepository()).cards)

MIGRATION = Path("src/policy_system/migrations/005_product_brand_settings.sql")
RENAME_MIGRATION = Path(
    "src/policy_system/migrations/017_rename_to_tax_and_benefits_policy_system.sql"
)
NAVIGATOR_RENAME_MIGRATION = Path(
    "src/policy_system/migrations/018_rename_to_tax_and_benefits_policy_navigator.sql"
)


@pytest.fixture(scope="module")
def postgres_socket() -> Iterator[str]:
    """Only a fresh local Unix socket: this fixture cannot touch an application database."""
    assert shutil.which("initdb") and shutil.which("pg_ctl"), "PostgreSQL test tools are required"
    with TemporaryDirectory(prefix="brand-options-pg.") as root:
        data, socket = Path(root) / "data", Path(root) / "socket"
        socket.mkdir()
        subprocess.run(
            ["initdb", "-D", str(data), "-A", "trust", "--encoding=UTF8", "--no-locale"],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["pg_ctl", "-D", str(data), "-l", str(Path(root) / "server.log"),
             "-o", f"-k {socket} -p 55440 -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True,
        )
        try:
            yield str(socket)
        finally:
            subprocess.run(
                ["pg_ctl", "-D", str(data), "-m", "fast", "-w", "stop"],
                check=True, capture_output=True,
            )


@pytest.fixture
def connection(postgres_socket: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(
        host=postgres_socket, port=55440, dbname="postgres", user=getpass.getuser(),
        autocommit=True,
    ) as conn:
        conn.execute(MIGRATION.read_text())
        conn.execute("TRUNCATE product_brand_settings")
        yield conn


class BrandRepository(SeedSqlMemoryRepository):
    def __init__(self, conn: psycopg.Connection) -> None:
        super().__init__()
        self.brand_connection = conn

    def brand_store(self) -> PostgresBrandStore:
        return PostgresBrandStore(self.brand_connection)


def client_for(repo: SeedSqlMemoryRepository):
    return create_app_and_mcp(lambda: PolicyService(repo))[0]


def test_saved_directions_and_shared_composition_survive_reconnect(connection, postgres_socket):
    saved = BrandConfiguration()
    saved.directions.jawn.service_name = "Tax and Benefits JAWN"
    saved.directions.jawn.acronym = "JAWN"
    saved.directions.jawn.expanded_name = "Joint Access Welfare Net"
    saved.directions.jawn.description = "Understand tax and benefit rules and review documents."
    saved.composition.analysis = AreaBrand(direction="jawn", palette="qc_navy")
    store = PostgresBrandStore(connection)
    assert store.read().revision == 0
    result = store.save(saved)
    assert result.revision == 1
    with psycopg.connect(
        host=postgres_socket, port=55440, dbname="postgres", user=getpass.getuser(),
        autocommit=True,
    ) as restarted:
        assert PostgresBrandStore(restarted).read() == result
        # Reapplying only the additive migration must never overwrite owner settings.
        restarted.execute(MIGRATION.read_text())
        assert PostgresBrandStore(restarted).read() == result
    with pytest.raises(HTTPException) as conflict:
        store.save(saved)
    assert conflict.value.status_code == 409
    result.directions.jawn.service_name = "JAWN policy tools"
    assert store.save(result).revision == 2


def _saved_with_names(
    connection: psycopg.Connection, neutral: str, agency: str,
) -> tuple[PostgresBrandStore, BrandConfiguration]:
    """Saves a configuration whose neutral and agency directions carry the given names."""
    saved = BrandConfiguration()
    saved.directions.neutral.service_name = neutral
    saved.directions.agency.service_name = agency
    saved.directions.jawn.service_name = "Tax and Benefits JAWN"
    saved.directions.jawn.acronym = "JAWN"
    saved.directions.jawn.expanded_name = "Joint Access Welfare Net"
    store = PostgresBrandStore(connection)
    assert store.save(saved).revision == 1
    return store, saved


@pytest.mark.parametrize(
    ("migrations", "expected_name", "expected_revision"),
    [
        ((RENAME_MIGRATION,), "Tax and Benefits Policy System", 2),
        ((NAVIGATOR_RENAME_MIGRATION,), "Tax and Benefits Policy Navigator", 2),
        ((RENAME_MIGRATION, NAVIGATOR_RENAME_MIGRATION), "Tax and Benefits Policy Navigator", 3),
    ],
)
def test_rename_migrations_update_only_old_default_names_and_run_twice(
    connection: psycopg.Connection,
    migrations: tuple[Path, ...],
    expected_name: str,
    expected_revision: int,
) -> None:
    """A row saved under an earlier default name takes the newer name; nothing else changes."""
    store, saved = _saved_with_names(connection, "Living Policy Manual", "Living Policy Manual")
    for migration in migrations:
        connection.execute(migration.read_text())
    renamed = store.read()
    assert renamed.revision == expected_revision
    assert renamed.directions.neutral.service_name == expected_name
    assert renamed.directions.agency.service_name == expected_name
    # An owner-chosen name and every other saved field stay as saved.
    assert renamed.directions.jawn == saved.directions.jawn
    assert renamed.composition == saved.composition
    # A second run changes nothing, not even the revision.
    connection.execute(migrations[-1].read_text())
    assert store.read() == renamed


def test_navigator_rename_updates_the_2026_12_05_name(connection: psycopg.Connection) -> None:
    store, _ = _saved_with_names(connection, "Tax and Benefits Policy System", "Owner chosen name")
    connection.execute(NAVIGATOR_RENAME_MIGRATION.read_text())
    renamed = store.read()
    assert renamed.directions.neutral.service_name == "Tax and Benefits Policy Navigator"
    assert renamed.directions.agency.service_name == "Owner chosen name"


@pytest.mark.parametrize("migration", [RENAME_MIGRATION, NAVIGATOR_RENAME_MIGRATION])
def test_rename_migration_leaves_an_unsaved_database_empty(
    connection: psycopg.Connection, migration: Path,
) -> None:
    connection.execute(migration.read_text())
    assert PostgresBrandStore(connection).read() == BrandConfiguration()


def test_default_brand_names_use_the_new_product_name() -> None:
    directions = BrandConfiguration().directions
    assert directions.neutral.service_name == "Tax and Benefits Policy Navigator"
    assert directions.agency.service_name == "Tax and Benefits Policy Navigator"


def test_only_platform_organization_owner_can_edit(connection):
    repo = BrandRepository(connection)
    app = client_for(repo)
    client = TestClient(app)
    payload = BrandConfiguration().model_dump(mode="json")
    assert app.state.auth0_runtime is None
    assert client.get("/api/v1/admin/branding").status_code == 503
    assert client.put("/api/v1/admin/branding", json=payload).status_code == 503
    with patch.dict(os.environ, {"AUTH0_OWNER_ORGANIZATION_ID": "org_Platform"}):
        for role, org in [
            ("owner", "org_Other"), ("supervisor", "org_Platform"),
            ("caseworker", "org_Platform"), ("reviewer", "org_Platform"),
            ("partner", "org_Platform"), ("owner", None),
        ]:
            app.dependency_overrides[require_staff_principal] = (
                lambda role=role, org=org: StaffPrincipal("test_principal", role, org)
            )
            assert client.get("/api/v1/admin/branding").status_code == 403
            assert client.put("/api/v1/admin/branding", json=payload).status_code == 403
        app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
            "test_principal", "owner", "org_Platform",
        )
        assert client.get("/api/v1/admin/branding").json()["persistent"] is True
        result = client.put("/api/v1/admin/branding", json=payload)
        assert result.status_code == 200 and result.json()["revision"] == 1
        assert client.put("/api/v1/admin/branding", json=payload).status_code == 409
        with patch.dict(os.environ, {"AUTH0_OWNER_ORGANIZATION_ID": ""}):
            assert client.get("/api/v1/admin/branding").status_code == 403
    assert connection.execute("SELECT count(*) FROM product_brand_settings").fetchone() == (1,)


def test_seed_mode_never_claims_persistence():
    repo = SeedSqlMemoryRepository()
    app = client_for(repo)
    app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
        "test_principal", "owner", "org_Platform",
    )
    with patch.dict(os.environ, {"AUTH0_OWNER_ORGANIZATION_ID": "org_Platform"}):
        client = TestClient(app)
        assert client.get("/api/v1/admin/branding").json()["persistent"] is False
        result = client.put(
            "/api/v1/admin/branding", json=BrandConfiguration().model_dump(mode="json"),
        )
        assert result.status_code == 503 and "read-only" in result.json()["detail"]
        assert client.get("/pre-issuance").status_code == 200


def test_payload_rejects_markup_arbitrary_tokens_and_case_fields(connection):
    for change in [
        {"service_name": "<script>alert(1)</script>"}, {"tagline": "text\nnewline"},
        {"palette": "url(https://example.test)"}, {"typography": "external font"},
        {"household": {"wages": 20}}, {"service_name": " "}, {"agency_name": "A" * 81},
        {"acronym": "A" * 25}, {"expanded_name": "<b>Full name</b>"},
        {"description": "private\nnewline"}, {"description": "D" * 321},
        {"acronym": "JAWN"}, {"expanded_name": "Joint Access Welfare Net"},
        {"description": "Description without an acronym"},
        {"acronym": "OTHER", "expanded_name": "Other name"},
    ]:
        with pytest.raises(ValidationError):
            BrandDirection.model_validate({
                "service_name": "Policy tools", "tagline": "Rule sources", **change,
            })
    for update in ({"revision": -1}, {"revision": True}, {"tenant": "org_a"}):
        with pytest.raises(ValidationError):
            BrandConfiguration.model_validate(update)
    with pytest.raises(ValidationError):
        AreaBrand.model_validate({"direction": "not_supported"})
    with pytest.raises(ValidationError):
        BrandConfiguration.model_validate({"composition": {"new_tenant": {}}})
    assert read_brand_configuration(BrandRepository(connection)).revision == 0


def test_acronym_explanations_are_optional_validated_brand_settings():
    direction = BrandDirection(
        service_name="Tax and Benefits JAWN", tagline="Rules with sources",
        acronym="JAWN", expanded_name="Joint Access Welfare Net",
        description="Understand rules & review documents.",
    )
    assert BrandDirection.model_validate(direction.model_dump()) == direction
    for field in ("acronym", "expanded_name", "description"):
        data = direction.model_dump()
        data[field] = "<script>bad</script>"
        with pytest.raises(ValidationError):
            BrandDirection.model_validate(data)
    plain = BrandDirection(service_name="Public tools", tagline="Rules with sources")
    assert not plain.acronym and not plain.expanded_name and not plain.description


def test_configured_acronym_has_a_separate_home_link_and_escaped_explanation():
    config = BrandConfiguration()
    config.composition.public.direction = "jawn"
    config.directions.jawn = BrandDirection(
        service_name="Tax and Benefits JAWN", tagline="Rules with sources",
        acronym="JAWN", expanded_name="Joint Access Welfare Net",
        description="Understand rules & review documents.",
    )
    page = render_ui_page(
        "index.html", branding=config, repo=SeedSqlMemoryRepository(),
    ).body.decode()
    assert '<a class="site-name" href="/">Tax and Benefits </a>' in page
    assert 'aria-describedby="brand-explanation-public">JAWN</summary>' in page
    assert "<strong>Joint Access Welfare Net</strong>" in page
    assert "<p>Understand rules &amp; review documents.</p>" in page
    assert "<details" not in page.split('class="site-name"', 1)[1].split("</a>", 1)[0]
    assert "<title>Tax and benefit rules with sources | Tax and Benefits JAWN</title>" in page
    # Changing brand direction must remove the old identity's explanation.
    config.composition.public.direction = "neutral"
    neutral = render_ui_page(
        "index.html", branding=config, repo=SeedSqlMemoryRepository(),
    ).body.decode()
    assert "data-brand-explainer" not in neutral
    assert 'class="site-name" href="/">Tax and Benefits Policy Navigator' in neutral


def test_actual_primary_and_dedicated_routes_receive_area_identity(connection):
    config = BrandConfiguration()
    config.composition.analysis = AreaBrand(direction="jawn", palette="harbor")
    config.composition.staff = AreaBrand(direction="agency", typography="editorial")
    config.directions.agency.agency_name = "Agency & Policy"
    PostgresBrandStore(connection).save(config)
    client = TestClient(client_for(BrandRepository(connection)))
    for path in {"/", "/tasks", "/capabilities", "/admin/brand-options"} | {
        card["href"].split("#")[0] for card in TOOL_CARDS
    }:
        page = client.get(path)
        assert page.status_code == 200, path
        assert page.text.count('aria-current="page"') == 1, path
        if area_for_path(path) == "analysis":
            assert 'data-brand-palette="harbor"' in page.text
            assert 'class="site-name" href="/">JAWN' in page.text
        if path == "/staff":
            assert "Agency &amp; Policy" in page.text
            assert 'data-brand-typography="editorial"' in page.text
    assert client.get("/api/v1/capabilities").json() == TOOL_CARDS
    assert "This public check never authorizes issuance." in client.get("/tasks").text
    assert client.post("/api/v1/staff/session").status_code == 503
    assert client.get("/static/qc-export.js").status_code == 200
    assert client.get("/api/v1/staff/qc-exports/schema?case_type=Active").status_code == 503
    assert client.post("/api/v1/staff/qc-exports/download", json={}).status_code == 503
    export_openapi = client.get("/openapi.json").json()["paths"][
        "/api/v1/staff/qc-exports/download"
    ]["post"]
    assert "text/plain" in export_openapi["responses"]["200"]["content"]
    assert client.get("/api/v1/partners/certifications").status_code == 503
    assert client.get("/api/v1/branding").headers["cache-control"] == "no-store, private"
    page = render_ui_page(
        "index.html", branding=config, repo=SeedSqlMemoryRepository(),
    ).body.decode()
    assert 'class="site-name" href="/">Tax and Benefits Policy Navigator' in page


def luminance(color: str) -> float:
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    return sum(v * weight for v, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))


def contrast(first: str, second: str) -> float:
    a, b = sorted((luminance(first), luminance(second)))
    return (b + 0.05) / (a + 0.05)


def test_every_palette_meets_text_and_control_contrast():
    for key, (_, action, hover, ink, muted, canvas, surface) in PALETTES.items():
        for background in (canvas, surface):
            for foreground in (action, ink, muted):
                assert contrast(foreground, background) >= 4.5, (key, foreground, background)
            assert contrast("#565c65", background) >= 3, key
        for button in (action, hover):
            assert contrast("#ffffff", button) >= 4.5, key
    assert brand_token_css().count("[data-brand-palette=") == len(PALETTES)
