from __future__ import annotations

from pathlib import Path

import yaml
from typer.testing import CliRunner

from sads.cli import app
from tests.conftest import make_git_repo

runner = CliRunner()


def run(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_cli_project_and_mission_flow(tmp_path: Path) -> None:
    run("init")
    repo = make_git_repo(tmp_path / "svc", {"go.mod": "module svc\n"})

    scan = run("project", "scan", str(repo))
    assert "stacks:   go" in scan
    assert "go test ./..." not in scan  # commands are lists in YAML, not shell strings
    assert "- test" in scan

    refused = runner.invoke(app, ["project", "add", str(repo)])
    assert refused.exit_code == 1
    assert "review" in refused.output

    assert "registered project 'svc'" in run("project", "add", str(repo), "--accept-proposal")
    assert "svc" in run("project", "list")

    mission_id = run("mission", "create", "svc", "Add a metrics endpoint").strip()
    plan = tmp_path / "plan.yaml"
    plan.write_text(
        yaml.safe_dump(
            {"tasks": [{"key": "metrics", "role": "backend-engineer", "title": "Add /metrics"}]}
        ),
        encoding="utf-8",
    )
    assert "plan attached" in run("mission", "plan", mission_id, str(plan))
    assert "approved" in run("mission", "approve", mission_id)
    assert '"status": "running"' in run("mission", "show", mission_id)
    listing = run("task", "list", "--project", "svc")
    assert "pending" in listing and "a0/3" in listing

    task_id = listing.split()[0]
    assert "required_gates" in run("task", "show", task_id)
    assert "cancelled (1 open tasks)" in run("mission", "cancel", mission_id)


def test_cli_reports_domain_errors_cleanly() -> None:
    run("init")
    result = runner.invoke(app, ["mission", "create", "missing-project", "Some goal here"])
    assert result.exit_code == 1
    assert result.output.startswith("error: no project")


def test_project_show_prints_accented_text_as_is(tmp_path: Path) -> None:
    config = {
        "version": 1,
        "name": "site",
        "instructions": "Site vitrine en français, à Lyon.",
        "gates": {"check": {"command": ["python", "-c", "pass"]}},
    }
    repo = make_git_repo(
        tmp_path / "site", {"README.md": "# site\n", ".sads/project.yaml": yaml.safe_dump(config)}
    )
    run("init")
    run("project", "add", str(repo))
    shown = run("project", "show", "site")
    assert "Site vitrine en français, à Lyon." in shown
    assert "\\xE7" not in shown
