"""API behind the dashboard's helpers: plan editing, project templates and the preview."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from sads.api.app import create_app
from sads.api.routes import preview
from sads.core.enums import TaskState
from sads.core.settings import Settings
from sads.db.models import AuditEvent, Mission, Task, TaskDependency
from sads.db.session import write_session
from sads.orchestrator.state_machine import transition
from sads.vcs.git import run_git
from tests.conftest import GIT_ID, make_git_repo

TOKEN = "p" * 43
H = {"Authorization": f"Bearer {TOKEN}"}
CONFIG = {"name": "site", "gates": {"site-check": {"command": ["python", "-c", "pass"]}}}


@pytest.fixture
def client(settings: Settings, engine: Engine) -> TestClient:
    return TestClient(create_app(settings, engine=engine, token=TOKEN))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path / "site", {"README.md": "# site\n"})


def register(client: TestClient, repo: Path) -> str:
    r = client.post("/api/v1/projects", json={"path": str(repo), "config": CONFIG}, headers=H)
    assert r.status_code == 201, r.text
    mission = client.post(
        "/api/v1/projects/site/missions", json={"goal": "Build the site"}, headers=H
    )
    assert mission.status_code == 201, mission.text
    return str(mission.json()["id"])


def plan(*keys: str) -> dict[str, Any]:
    tasks: list[dict[str, Any]] = []
    for i, key in enumerate(keys):
        tasks.append(
            {
                "key": key,
                "role": "frontend-engineer",
                "title": f"Page {key}",
                "depends_on": [keys[0]] if i else [],
            }
        )
    return {"summary": "pages", "tasks": tasks}


# --- plan editing ----------------------------------------------------------------------


def test_a_proposed_plan_can_be_edited_before_approval(
    client: TestClient, repo: Path, session_factory: sessionmaker[Session]
) -> None:
    mid = register(client, repo)
    first = client.post(
        f"/api/v1/missions/{mid}/plan", json={"plan": plan("base", "a", "b")}, headers=H
    )
    assert first.status_code == 200, first.text
    old_ids = {t["id"] for t in first.json()}

    edited = client.put(
        f"/api/v1/missions/{mid}/plan", json={"plan": plan("base", "contact")}, headers=H
    )
    assert edited.status_code == 200, edited.text
    detail = client.get(f"/api/v1/missions/{mid}", headers=H).json()
    assert detail["status"] == "awaiting_plan_approval"
    assert sorted(t["plan_key"] for t in detail["tasks"]) == ["base", "contact"]
    assert [t["key"] for t in detail["plan"]["tasks"]] == ["base", "contact"]
    with session_factory() as s:
        assert not s.scalars(select(Task).where(Task.id.in_(old_ids))).all()
        assert len(s.scalars(select(TaskDependency)).all()) == 1
        audit = s.scalars(select(AuditEvent).where(AuditEvent.action == "mission:edit_plan")).one()
        assert audit.actor.startswith("user:") and "3 planned tasks replaced by 2" in audit.reason

    # An invalid edit changes nothing.
    bad = {
        "tasks": [{"key": "x", "role": "frontend-engineer", "title": "Loop", "depends_on": ["x"]}]
    }
    refused = client.put(f"/api/v1/missions/{mid}/plan", json={"plan": bad}, headers=H)
    assert refused.status_code in (400, 422)
    assert len(client.get(f"/api/v1/missions/{mid}", headers=H).json()["tasks"]) == 2

    assert client.post(f"/api/v1/missions/{mid}/approve", json={}, headers=H).status_code == 200
    late = client.put(f"/api/v1/missions/{mid}/plan", json={"plan": plan("z")}, headers=H)
    assert late.status_code == 400
    assert "awaits approval" in late.json()["detail"]


def test_a_plan_with_activity_cannot_be_edited(
    client: TestClient, repo: Path, session_factory: sessionmaker[Session]
) -> None:
    mid = register(client, repo)
    client.post(f"/api/v1/missions/{mid}/plan", json={"plan": plan("base")}, headers=H)
    with write_session(session_factory) as s:
        task = s.scalars(select(Task).where(Task.mission_id == mid)).one()
        transition(s, task, TaskState.CANCELLED, actor="user:test")
        s.commit()
    refused = client.put(f"/api/v1/missions/{mid}/plan", json={"plan": plan("other")}, headers=H)
    assert refused.status_code == 400
    assert "already have activity" in refused.json()["detail"]


# --- templates -------------------------------------------------------------------------


def test_templates_are_listed_and_a_project_is_created_from_one(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "Template Test")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "template@example.invalid")
    listed = client.get("/api/v1/templates", headers=H).json()
    static = next(t for t in listed if t["name"] == "static-web")
    assert ".sads/project.yaml" in static["files"]

    body = {"path": str(tmp_path / "studio"), "template": "static-web", "description": "A studio."}
    created = client.post("/api/v1/projects/init", json=body, headers=H)
    assert created.status_code == 201, created.text
    assert created.json()["name"] == "studio"
    assert "site-check" in created.json()["config"]["gates"]

    again = client.post("/api/v1/projects/init", json=body, headers=H)
    assert again.status_code == 400
    assert "nothing was written" in again.json()["detail"]
    unknown = client.post("/api/v1/projects/init", json={**body, "template": "nope"}, headers=H)
    assert unknown.status_code == 400


# --- preview ---------------------------------------------------------------------------


@pytest.fixture
def built(
    client: TestClient, repo: Path, session_factory: sessionmaker[Session]
) -> tuple[str, Path]:
    """A mission whose integration branch holds a small site; main does not."""
    mid = register(client, repo)
    branch = "sads/integration/preview"
    run_git(repo, "switch", "-q", "-c", branch)
    (repo / "site" / "css").mkdir(parents=True)
    (repo / "site" / "index.html").write_text(
        '<!doctype html><link rel="stylesheet" href="css/style.css"><h1>Studio</h1>'
        "<script>document.title='ran'</script>",
        encoding="utf-8",
    )
    (repo / "site" / "css" / "style.css").write_text("h1{color:red}", encoding="utf-8")
    (repo / "site" / "about").mkdir()
    (repo / "site" / "about" / "index.html").write_text("<h1>About</h1>", encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "site")
    run_git(repo, "switch", "-q", "main")
    (repo / "uncommitted.html").write_text("secret draft", encoding="utf-8")
    with write_session(session_factory) as s:
        s.get_one(Mission, mid).integration_branch = branch
        s.commit()
    return mid, repo


def link(client: TestClient, mid: str) -> dict[str, Any]:
    r = client.post(f"/api/v1/missions/{mid}/preview", headers=H)
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def test_preview_serves_the_integration_commit_sandboxed(
    client: TestClient, built: tuple[str, Path]
) -> None:
    mid, repo = built
    data = link(client, mid)
    assert data["entry"] == "site/index.html"
    assert data["commit"] == run_git(repo, "rev-parse", "sads/integration/preview").stdout.strip()
    page = client.get(data["url"])  # no token: the signed link is the credential
    assert page.status_code == 200
    assert page.headers["content-type"] == "text/html; charset=utf-8"
    csp = page.headers["content-security-policy"]
    assert (
        csp.startswith("sandbox;") and "allow-scripts" not in csp and "allow-same-origin" not in csp
    )
    assert "script-src 'none'" in csp
    assert page.headers["cache-control"] == "no-store"
    assert "<h1>Studio</h1>" in page.text

    base = data["url"].rsplit("/", 2)[0]  # .../<sig>/site
    css = client.get(f"{base}/site/css/style.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert client.get(f"{base}/site/about/").text == "<h1>About</h1>"
    assert client.get(f"{base}/site/about").text == "<h1>About</h1>"


@pytest.mark.parametrize(
    "path",
    [
        "uncommitted.html",
        "site/missing.html",
        "../../etc/passwd",
        ".git/config",
        "site\\index.html",
    ],
)
def test_preview_serves_nothing_outside_the_commit(
    client: TestClient, built: tuple[str, Path], path: str
) -> None:
    mid, _repo = built
    prefix = link(client, mid)["url"].rsplit("/", 2)[0].rsplit("/", 1)[0]
    assert client.get(f"{prefix}/{path}").status_code in (403, 404)


def test_preview_links_are_signed_and_expire(
    client: TestClient, built: tuple[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    mid, _repo = built
    url: str = link(client, mid)["url"]
    _, _, _mission, commit, expires, sig, *rest = url.split("/")
    tail = "/".join(rest)
    forged = url.replace(sig, "0" * len(sig))
    assert client.get(forged).status_code == 403
    longer = url.replace(f"/{expires}/", f"/{int(expires) + 3600}/")
    assert client.get(longer).status_code == 403  # the expiry is part of the signature
    other = url.replace(commit, "f" * 40)
    assert client.get(other).status_code == 403
    later = time.time() + preview.PREVIEW_TTL_S + 5
    monkeypatch.setattr(preview, "_now", lambda: later)
    assert client.get(url).status_code == 403
    assert tail == "site/index.html"


def test_preview_needs_an_integration_branch(client: TestClient, repo: Path) -> None:
    mid = register(client, repo)
    r = client.post(f"/api/v1/missions/{mid}/preview", headers=H)
    assert r.status_code == 404
    assert client.post(f"/api/v1/missions/{mid}/preview").status_code == 401


def test_roles_lists_dispatchable_roles(client: TestClient) -> None:
    roles = {r["name"]: r for r in client.get("/api/v1/roles", headers=H).json()}
    assert "frontend-engineer" in roles and not roles["frontend-engineer"]["read_only"]
    assert roles["code-reviewer"]["read_only"]
    assert "master-orchestrator" not in roles  # not dispatchable
