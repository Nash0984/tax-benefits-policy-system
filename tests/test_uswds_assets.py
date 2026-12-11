"""The vendored USWDS files are served, packaged and loaded by every page."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from policy_system.api_and_mcp import PolicyService, create_app_and_mcp
from policy_system.seed_repository import SeedSqlMemoryRepository
from policy_system.settings import PolicySystemSettings
from policy_system.ui_pages import UI_DIR

ROOT = Path(__file__).resolve().parents[1]

USWDS = UI_DIR / "static" / "uswds"


@pytest.fixture(scope="module")
def http() -> TestClient:
    repository = SeedSqlMemoryRepository(
        ROOT / "src/policy_system/migrations/002_seed_programs.sql",
    )
    service = PolicyService(repository, settings=PolicySystemSettings())
    app, _ = create_app_and_mcp(lambda: service)
    return TestClient(app)


def test_stylesheet_script_font_and_sprite_are_served_from_the_app(http: TestClient) -> None:
    css = http.get("/static/uswds/css/uswds.min.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    js = http.get("/static/uswds/js/uswds.min.js")
    assert js.status_code == 200
    assert js.headers["content-type"].startswith("application/javascript")
    font = http.get("/static/uswds/fonts/source-sans-pro/sourcesanspro-regular-webfont.woff2")
    assert font.status_code == 200
    assert font.headers["content-type"] == "font/woff2"
    assert font.content == (
        USWDS / "fonts" / "source-sans-pro" / "sourcesanspro-regular-webfont.woff2"
    ).read_bytes()
    sprite = http.get("/static/uswds/img/sprite.svg")
    assert sprite.status_code == 200
    assert sprite.headers["content-type"] == "image/svg+xml"
    assert sprite.content == (USWDS / "img" / "sprite.svg").read_bytes()


def test_static_route_never_leaves_the_static_folder(http: TestClient) -> None:
    assert http.get("/static/uswds/../../ui_pages.py").status_code == 404
    assert http.get("/static/%2e%2e/%2e%2e/ui_pages.py").status_code == 404
    assert http.get("/static/uswds/css").status_code == 404
    assert http.get("/static/uswds/css/missing.css").status_code == 404


def test_every_file_the_stylesheet_names_is_vendored() -> None:
    import re

    css = (USWDS / "css" / "uswds.min.css").read_text(encoding="utf-8")
    names = set(re.findall(r"url\(\.\./([^)]+)\)", css))
    # The unused usa-hero component is the one image left out.
    missing = {name for name in names if not (USWDS / name).is_file()} - {"img/hero.jpg"}
    assert not missing


def test_vendored_package_keeps_its_license_and_version_note() -> None:
    assert (USWDS / "LICENSE.md").read_text(encoding="utf-8").strip()
    assert "3.14.0" in (USWDS / "README.md").read_text(encoding="utf-8")


def test_package_data_lists_the_vendored_folders() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text()
    for pattern in (
        "ui/static/uswds/*", "ui/static/uswds/css/*", "ui/static/uswds/js/*",
        "ui/static/uswds/fonts/*/*", "ui/static/uswds/img/*",
        "ui/static/uswds/img/usa-icons/*", "ui/static/uswds/img/usa-icons-bg/*",
    ):
        assert f'"{pattern}"' in pyproject


@pytest.mark.parametrize("filename", sorted(p.name for p in UI_DIR.glob("*.html")))
def test_every_page_loads_uswds_before_the_project_stylesheet(
    filename: str,
) -> None:
    html = (UI_DIR / filename).read_text(encoding="utf-8")
    assert html.index("/static/uswds/css/uswds.min.css") < html.index("/static/project.css")
    assert "/static/uswds/js/uswds-init.min.js" in html
    assert "/static/uswds/js/uswds.min.js" in html
