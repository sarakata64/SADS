"""The API serves the built dashboard, with a strict content security policy."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from sads.api.app import create_app
from sads.core.settings import Settings

TOKEN = "d" * 43


def test_dashboard_is_served_with_security_headers(
    settings: Settings, engine: Engine, tmp_path: Path
) -> None:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>SADS</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    settings.dashboard_dir = dist
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))

    page = client.get("/")
    assert page.status_code == 200 and "<title>SADS</title>" in page.text
    csp = page.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert page.headers["x-content-type-options"] == "nosniff"
    assert client.get("/assets/app.js").text == "console.log(1)"
    # The API keeps its own rules: the token is still required, and no CSP is added.
    api = client.get("/api/v1/projects")
    assert api.status_code == 401 and "content-security-policy" not in api.headers
    assert client.get("/livez").json() == {"status": "ok"}
    assert client.get("/../pyproject.toml").status_code == 404


def test_no_dashboard_without_a_build(settings: Settings, engine: Engine, tmp_path: Path) -> None:
    settings.dashboard_dir = tmp_path / "missing"
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/").status_code == 404
    assert client.get("/livez").status_code == 200
