"""Exercise shared branding with real PostgreSQL and the application's actual page shell.

Ported from GitHub main. Migration 014 creates the brand table (main's 005) and migration 015
does the work of main's 017 and 018 renames in one file.
"""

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

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.connect_software.tool_directory import load_tool_directory
from policy_system.stored_records.repository import PolicyRepository
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.brand_settings import (
    PALETTES,
    AreaBrand,
    BrandComposition,
    BrandConfiguration,
    BrandDirection,
    PostgresBrandStore,
    area_for_path,
    brand_token_css,
    read_brand_configuration,
)
from policy_system.web_app.site_navigation_store import parse_site_navigation_sql
from policy_system.web_app.site_pages import (
    build_page_environment,
    build_site_shell,
    render_site_page,
    render_task_directory,
)
from policy_system.work_a_case.staff_access import require_document_review_staff
from policy_system.work_a_case.staff_principal import StaffPrincipal, require_staff_principal

TOOL_CARDS = list(load_tool_directory(SeedSqlMemoryRepository()).cards)

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "migrations" / "014_brand_settings_and_site_navigation.sql"
PRODUCT_JOURNEY_MIGRATION = ROOT / "migrations" / "024_product_journeys.sql"
REVIEW_QUEUE_ACCESS_MIGRATION = ROOT / "migrations" / "025_review_queue_access.sql"
SOFTWARE_WORKSPACE_MIGRATION = ROOT / "migrations" / "054_audience_based_software_workspace.sql"
SCREENING_STEPS_MIGRATION = ROOT / "migrations" / "055_screening_step_pages.sql"
NAVIGATOR_RENAME_MIGRATION = (
    ROOT / "migrations" / "015_rename_saved_brand_to_tax_and_benefits_policy_navigator.sql"
)


@pytest.fixture(scope="module")
def postgres_socket() -> Iterator[str]:
    """Only a fresh local Unix socket: this fixture cannot touch an application database."""
    assert shutil.which("initdb") and shutil.which("pg_ctl"), "PostgreSQL test tools are required"
    from isolated_postgres import postgres_subprocess_env

    pg_env = postgres_subprocess_env()
    with TemporaryDirectory(prefix="brand-options-pg.") as root:
        data, socket = Path(root) / "data", Path(root) / "socket"
        socket.mkdir()
        subprocess.run(
            ["initdb", "-D", str(data), "-A", "trust", "--encoding=UTF8", "--no-locale"],
            check=True, capture_output=True, env=pg_env,
        )
        subprocess.run(
            ["pg_ctl", "-D", str(data), "-l", str(Path(root) / "server.log"),
             "-o", f"-k {socket} -p 55440 -c listen_addresses=''", "-w", "start"],
            check=True, capture_output=True, env=pg_env,
        )
        try:
            yield str(socket)
        finally:
            subprocess.run(
                ["pg_ctl", "-D", str(data), "-m", "fast", "-w", "stop"],
                check=True, capture_output=True, env=pg_env,
            )


@pytest.fixture
def connection(postgres_socket: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(
        host=postgres_socket, port=55440, dbname="postgres", user=getpass.getuser(),
        autocommit=True,
    ) as conn:
        conn.execute(MIGRATION.read_text())
        conn.execute(PRODUCT_JOURNEY_MIGRATION.read_text())
        conn.execute(REVIEW_QUEUE_ACCESS_MIGRATION.read_text())
        conn.execute(SOFTWARE_WORKSPACE_MIGRATION.read_text())
        conn.execute(SCREENING_STEPS_MIGRATION.read_text())
        conn.execute("TRUNCATE product_brand_settings")
        yield conn


class BrandRepository(SeedSqlMemoryRepository):
    def __init__(self, conn: psycopg.Connection) -> None:
        super().__init__()
        self.brand_connection = conn

    def brand_store(self) -> PostgresBrandStore:
        return PostgresBrandStore(self.brand_connection)


def client_for(repo: SeedSqlMemoryRepository):
    app, _ = create_app_and_mcp(lambda: PolicyService(repo))
    app.dependency_overrides[require_document_review_staff] = lambda: StaffPrincipal(
        subject="test-reviewer",
        role="caseworker",
        organization_id="test-agency",
    )
    return app


def test_saved_directions_and_shared_composition_survive_reconnect(connection, postgres_socket):
    saved = BrandConfiguration()
    saved.directions.jawn.service_name = "Tax and Benefits JAWN"
    saved.directions.jawn.acronym = "JAWN"
    saved.directions.jawn.expanded_name = "Joint Access Welfare Network"
    saved.directions.jawn.description = "Understand tax and benefit rules and review documents."
    saved.composition.analysis = AreaBrand(
        direction="jawn", palette="qc_navy", show_jawn_wordmark=False,
    )
    store = PostgresBrandStore(connection)
    assert store.read().revision == 0
    result = store.save(saved)
    assert result.revision == 1
    with psycopg.connect(
        host=postgres_socket, port=55440, dbname="postgres", user=getpass.getuser(),
        autocommit=True,
    ) as restarted:
        assert PostgresBrandStore(restarted).read() == result
        assert not PostgresBrandStore(restarted).read().composition.analysis.show_jawn_wordmark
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
    saved.directions.jawn.expanded_name = "Joint Access Welfare Network"
    store = PostgresBrandStore(connection)
    assert store.save(saved).revision == 1
    return store, saved


@pytest.mark.parametrize("earlier_name", ["Living Policy Manual", "Tax and Benefits Policy System"])
def test_rename_migration_updates_only_old_default_names_and_runs_twice(
    connection: psycopg.Connection, earlier_name: str,
) -> None:
    """A row saved under an earlier default name takes the newer name; nothing else changes."""
    store, saved = _saved_with_names(connection, earlier_name, earlier_name)
    connection.execute(NAVIGATOR_RENAME_MIGRATION.read_text())
    renamed = store.read()
    assert renamed.revision == 2
    assert renamed.directions.neutral.service_name == "Tax and Benefits Policy Navigator"
    assert renamed.directions.agency.service_name == "Tax and Benefits Policy Navigator"
    # An owner-chosen name and every other saved field stay as saved.
    assert renamed.directions.jawn == saved.directions.jawn
    assert renamed.composition == saved.composition
    # A second run changes nothing, not even the revision.
    connection.execute(NAVIGATOR_RENAME_MIGRATION.read_text())
    assert store.read() == renamed


def test_navigator_rename_updates_the_2026_12_05_name(connection: psycopg.Connection) -> None:
    store, _ = _saved_with_names(connection, "Tax and Benefits Policy System", "Owner chosen name")
    connection.execute(NAVIGATOR_RENAME_MIGRATION.read_text())
    renamed = store.read()
    assert renamed.directions.neutral.service_name == "Tax and Benefits Policy Navigator"
    assert renamed.directions.agency.service_name == "Owner chosen name"


def test_rename_migration_leaves_an_unsaved_database_empty(
    connection: psycopg.Connection,
) -> None:
    connection.execute(NAVIGATOR_RENAME_MIGRATION.read_text())
    assert PostgresBrandStore(connection).read() == BrandConfiguration()


def test_default_brand_names_use_the_new_product_name() -> None:
    configuration = BrandConfiguration()
    directions = configuration.directions
    assert directions.neutral.service_name == "Tax and Benefits Policy Navigator"
    assert directions.agency.service_name == "Tax and Benefits Policy Navigator"
    assert directions.jawn.acronym == "JAWN"
    assert directions.jawn.expanded_name == "Joint Access Welfare Network"
    assert all(
        getattr(configuration.composition, area).direction == "neutral"
        for area in ("public", "analysis", "policy", "staff", "partners", "developer")
    )


def test_only_platform_organization_owner_can_edit(connection):
    repo = BrandRepository(connection)
    app = client_for(repo)
    client = TestClient(app)
    payload = BrandConfiguration().model_dump(mode="json")
    payload["composition"]["public"]["show_jawn_wordmark"] = False
    # Without OIDC configured, protected brand settings fail closed with 503.
    assert client.get("/api/v1/admin/branding").status_code == 503
    assert client.put("/api/v1/admin/branding", json=payload).status_code == 503
    with patch.dict(os.environ, {"PLATFORM_OWNER_ORGANIZATION_ID": "org_Platform"}):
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
            "test_principal", "owner", "org_Platform", aal_level="AAL3",
        )
        assert client.get("/api/v1/admin/branding").json()["persistent"] is True
        result = client.put("/api/v1/admin/branding", json=payload)
        assert result.status_code == 200 and result.json()["revision"] == 1
        saved = client.get("/api/v1/admin/branding").json()["configuration"]
        assert saved["composition"]["public"]["show_jawn_wordmark"] is False
        assert client.put("/api/v1/admin/branding", json=payload).status_code == 409
    with patch.dict(os.environ, {"PLATFORM_OWNER_ORGANIZATION_ID": ""}):
            assert client.get("/api/v1/admin/branding").status_code == 403
    assert connection.execute("SELECT count(*) FROM product_brand_settings").fetchone() == (1,)


def test_seed_mode_never_claims_persistence():
    repo = SeedSqlMemoryRepository()
    app = client_for(repo)
    app.dependency_overrides[require_staff_principal] = lambda: StaffPrincipal(
        "test_principal", "owner", "org_Platform", aal_level="AAL3",
    )
    with patch.dict(os.environ, {"PLATFORM_OWNER_ORGANIZATION_ID": "org_Platform"}):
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
        {"acronym": "JAWN"}, {"expanded_name": "Joint Access Welfare Network"},
        {"description": "Description without an acronym"},
        {"acronym": "OTHER", "expanded_name": "Other name"},
    ]:
        with pytest.raises(ValidationError):
            BrandDirection.model_validate({
                "service_name": "Policy tools", "tagline": "Rule sources", **change,
            })
    for update in ({"revision": -1}, {"revision": True}, {"organization": "org_a"}):
        with pytest.raises(ValidationError):
            BrandConfiguration.model_validate(update)
    with pytest.raises(ValidationError):
        AreaBrand.model_validate({"direction": "not_supported"})
    with pytest.raises(ValidationError):
        BrandConfiguration.model_validate({"composition": {"new_area": {}}})
    assert read_brand_configuration(BrandRepository(connection)).revision == 0


def test_acronym_explanations_are_optional_validated_brand_settings():
    direction = BrandDirection(
        service_name="Tax and Benefits JAWN", tagline="Rules with sources",
        acronym="JAWN", expanded_name="Joint Access Welfare Network",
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


def _capabilities_page(config: BrandConfiguration) -> str:
    repo = SeedSqlMemoryRepository()
    directory = load_tool_directory(repo)
    return render_site_page(
        build_page_environment(), "capabilities.html",
        {
            "site": build_site_shell(repo, "/capabilities", branding=config),
            "task_directory": render_task_directory(directory, config),
        },
        repo=repo, active_path="/capabilities", branding=config,
    ).body.decode()


def test_configured_acronym_has_a_separate_home_link_and_escaped_explanation():
    config = BrandConfiguration()
    config.composition.public.direction = "jawn"
    config.directions.jawn = BrandDirection(
        service_name="Tax and Benefits JAWN", tagline="Rules with sources",
        acronym="JAWN", expanded_name="Joint Access Welfare Network",
        description="Understand rules & review documents.",
    )
    page = _capabilities_page(config)
    assert '<a class="site-name" href="/">Tax and Benefits </a>' in page
    assert 'aria-describedby="brand-explanation-public">JAWN</summary>' in page
    assert "<strong>Joint Access Welfare Network</strong>" in page
    assert "<p>Understand rules &amp; review documents.</p>" in page
    assert "<details" not in page.split('class="site-name"', 1)[1].split("</a>", 1)[0]
    assert "<title>Program coverage | Tax and Benefits JAWN</title>" in page
    # Changing brand direction must remove the old identity's explanation.
    config.composition.public.direction = "neutral"
    neutral = _capabilities_page(config)
    assert "data-brand-explainer" not in neutral
    assert 'class="site-name" href="/">Tax and Benefits Policy Navigator' in neutral


def test_jawn_wordmark_defaults_on_and_can_be_disabled_for_an_area():
    existing_composition = BrandComposition.model_validate({
        "public": {"direction": "neutral"},
        "analysis": {"direction": "jawn"},
    })
    assert existing_composition.public.show_jawn_wordmark
    assert existing_composition.analysis.show_jawn_wordmark
    existing_composition.public.show_jawn_wordmark = False
    assert not existing_composition.public.show_jawn_wordmark
    assert not hasattr(
        BrandConfiguration(composition=existing_composition).for_area("public"),
        "show_jawn_wordmark",
    )


def test_jawn_wordmark_uses_the_saved_area_switch_and_local_assets():
    config = BrandConfiguration()
    enabled = _capabilities_page(config)
    assert '<jawn-wordmark class="site-jawn-wordmark" name="Navigator" href="/">' in enabled
    assert '<a href="/">Navigator</a> JAWN</jawn-wordmark>' in enabled
    assert 'href="/static/jawn-wordmark.css"' in enabled
    assert 'src="/static/jawn-wordmark.js"' in enabled

    config.composition.public.show_jawn_wordmark = False
    disabled = _capabilities_page(config)
    assert "site-jawn-wordmark" not in disabled
    assert "/static/jawn-wordmark.css" not in disabled
    assert "/static/jawn-wordmark.js" not in disabled


def test_brand_admin_has_an_area_level_jawn_switch():
    source = (ROOT / "src/policy_system/static/brand-options.js").read_text()
    assert "Show the small JAWN mark" in source
    assert '"composition." + area + ".show_jawn_wordmark"' in source
    assert "input.checked" in source


def test_actual_primary_and_dedicated_routes_receive_area_identity(connection):
    config = BrandConfiguration()
    config.composition.analysis = AreaBrand(
        direction="jawn", palette="harbor", show_jawn_wordmark=False,
    )
    config.composition.staff = AreaBrand(direction="agency", typography="editorial")
    config.directions.agency.agency_name = "Agency & Policy"
    PostgresBrandStore(connection).save(config)
    client = TestClient(client_for(BrandRepository(connection)))
    for path in {"/", "/tasks", "/capabilities", "/admin/brand-options"} | {
        card["href"].split("#")[0] for card in TOOL_CARDS
    }:
        page = client.get(path)
        # The 4.4.0 staff and partner workspaces stay closed while their sign-in is not set up.
        assert page.status_code == (503 if path in {"/staff", "/partners"} else 200), path
        assert page.text.count('aria-current="page"') == 1, path
        if area_for_path(path) == "analysis":
            assert 'data-brand-palette="harbor"' in page.text
            assert 'aria-describedby="brand-explanation-analysis">JAWN</summary>' in page.text
            assert "<strong>Joint Access Welfare Network</strong>" in page.text
            assert "site-jawn-wordmark" not in page.text
        if path == "/staff":
            assert "Agency &amp; Policy" in page.text
            assert 'data-brand-typography="editorial"' in page.text
        if area_for_path(path) == "public":
            assert "site-jawn-wordmark" in page.text
    assert client.get("/api/v1/capabilities").json() == TOOL_CARDS
    assert "This public check never authorizes issuance." in client.get("/tasks").text
    assert client.get("/api/v1/branding").headers["cache-control"] == "no-store, private"
    assert client.get("/api/v1/branding").json()["composition"]["public"]["show_jawn_wordmark"]
    # A seed repository has no saved settings, so its pages keep the default identity.
    page = TestClient(client_for(SeedSqlMemoryRepository())).get("/").text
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


def test_postgres_and_seed_repositories_read_the_same_site_navigation(connection):
    """Database-backed product journeys and task links match the development seed."""
    from_seed = parse_site_navigation_sql(
        "\n".join((
            MIGRATION.read_text(),
            PRODUCT_JOURNEY_MIGRATION.read_text(),
            REVIEW_QUEUE_ACCESS_MIGRATION.read_text(),
            SOFTWARE_WORKSPACE_MIGRATION.read_text(),
            SCREENING_STEPS_MIGRATION.read_text(),
        ))
    )
    from_tables = PolicyRepository(connection).read_site_navigation()
    assert from_tables == from_seed
    assert from_tables == SeedSqlMemoryRepository().read_site_navigation()
    assert len(from_tables.capability_cards) == len(TOOL_CARDS)
    assert [item["journey_key"] for item in from_tables.product_journeys] == [
        "benefits-help", "casework", "rules-and-integrations", "software-integration",
    ]
    # Running the migration again refreshes the rows without duplicating them.
    connection.execute(MIGRATION.read_text())
    connection.execute(PRODUCT_JOURNEY_MIGRATION.read_text())
    connection.execute(REVIEW_QUEUE_ACCESS_MIGRATION.read_text())
    connection.execute(SOFTWARE_WORKSPACE_MIGRATION.read_text())
    connection.execute(SCREENING_STEPS_MIGRATION.read_text())
    assert PolicyRepository(connection).read_site_navigation() == from_seed
