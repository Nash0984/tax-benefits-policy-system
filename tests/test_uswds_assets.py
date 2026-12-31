"""The vendored USWDS files are served, packaged and loaded by every page.

Ported from GitHub main. Main kept static HTML pages with a shared head partial; here every
page is a Jinja template that extends templates/layout.html, which holds that head once.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from policy_system.connect_software.http_api import PolicyService, create_app_and_mcp
from policy_system.stored_records.seed_repository import SeedSqlMemoryRepository
from policy_system.web_app.site_pages import STATIC_DIR, TEMPLATES_DIR

ROOT = Path(__file__).resolve().parents[1]
USWDS = STATIC_DIR / "uswds"
PAGE_TEMPLATES = sorted(
    path.name for path in TEMPLATES_DIR.glob("*.html") if path.name != "layout.html"
)


@pytest.fixture(scope="module")
def http() -> TestClient:
    service = PolicyService(SeedSqlMemoryRepository())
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
    assert http.get("/static/uswds/../../settings.py").status_code == 404
    assert http.get("/static/%2e%2e/%2e%2e/settings.py").status_code == 404
    assert http.get("/static/uswds/css").status_code == 404
    assert http.get("/static/uswds/css/missing.css").status_code == 404


def test_every_file_the_stylesheet_names_is_vendored() -> None:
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
        "static/uswds/*", "static/uswds/css/*", "static/uswds/js/*",
        "static/uswds/fonts/*/*", "static/uswds/img/*",
        "static/uswds/img/usa-icons/*", "static/uswds/img/usa-icons-bg/*",
    ):
        assert f'"{pattern}"' in pyproject


def test_the_shared_layout_loads_uswds_before_the_project_stylesheet() -> None:
    layout = (TEMPLATES_DIR / "layout.html").read_text(encoding="utf-8")
    assert layout.index("/static/uswds/css/uswds.min.css") < layout.index("/static/project.css")
    assert layout.index("/static/project.css") < layout.index("/static/brand-tokens.css")
    assert "/static/uswds/js/uswds-init.min.js" in layout.split("</head>", 1)[0]
    assert "/static/uswds/js/uswds.min.js" in layout.split("</head>", 1)[1]


@pytest.mark.parametrize("filename", PAGE_TEMPLATES)
def test_every_page_template_extends_the_one_shared_layout(filename: str) -> None:
    raw = (TEMPLATES_DIR / filename).read_text(encoding="utf-8")
    assert raw.startswith(('{% extends "layout.html" %}', '{% extends "base.html" %}')), filename
    assert "<!DOCTYPE" not in raw and "<head>" not in raw, filename
    assert "/static/uswds/css/uswds.min.css" not in raw, filename


def test_partials_are_fragments_not_pages() -> None:
    for path in (TEMPLATES_DIR / "partials").glob("*.html"):
        raw = path.read_text(encoding="utf-8")
        assert "<html" not in raw and "{% extends" not in raw, path.name
