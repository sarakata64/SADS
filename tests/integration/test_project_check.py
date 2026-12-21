"""``sads project check``: a repository's gates run as SADS runs them, without SADS data."""

from __future__ import annotations

import sys
from pathlib import Path

from typer.testing import CliRunner

from sads.cli import app
from sads.vcs.git import run_git
from tests.conftest import GIT_ID, make_git_repo

runner = CliRunner()
PY = sys.executable.replace("\\", "/")

# 'build' needs what 'configure' wrote: they only pass in the declared order.
PROJECT = f"""
version: 1
name: demo
gates:
  configure:
    command: ["{PY}", "-c", "open('configured', 'w').write('ok')"]
  build:
    command: ["{PY}", "-c", "import sys; sys.exit(0 if open('configured').read() == 'ok' else 3)"]
  test:
    command: ["{PY}", "-c", "import sys; print('2 tests failed'); sys.exit(1)"]
  lint:
    command: ["{PY}", "-c", "pass"]
    mandatory: false
"""


def repo(tmp_path: Path) -> Path:
    return make_git_repo(
        tmp_path / "repo", {".sads/project.yaml": PROJECT, ".gitignore": "configured\n"}
    )


def test_runs_the_mandatory_gates_in_declared_order_and_fails_on_a_failure(
    tmp_path: Path, isolated_env: Path
) -> None:
    result = runner.invoke(app, ["project", "check", str(repo(tmp_path))])
    assert result.exit_code == 1, result.output
    lines = [line.split() for line in result.output.splitlines() if line.startswith("  ")]
    assert [(words[0], words[1]) for words in lines] == [
        ("passed", "secret-scan"),
        ("passed", "configure"),
        ("passed", "build"),
        ("FAILED", "test"),
    ]
    assert "2 tests failed" in result.output  # the end of the failing gate's log
    assert "3 passed, 1 not passed" in result.output


def test_only_the_named_gates(tmp_path: Path, isolated_env: Path) -> None:
    path = repo(tmp_path)
    result = runner.invoke(
        app, ["project", "check", str(path), "--gate", "lint", "--gate", "configure"]
    )
    assert result.exit_code == 0, result.output
    gates = [line.split()[1] for line in result.output.splitlines() if line.startswith("  ")]
    assert gates == ["secret-scan", "configure", "lint"]  # declared order, not the asked one
    unknown = runner.invoke(app, ["project", "check", str(path), "--gate", "deploy"])
    assert unknown.exit_code == 2 and "not declared" in unknown.output


def test_a_committed_secret_fails_the_check(tmp_path: Path, isolated_env: Path) -> None:
    path = repo(tmp_path)
    run_git(path, "checkout", "-q", "-b", "feature")
    (path / "settings.py").write_text('KEY = "AKIA' + "Z7Q2" * 4 + '"\n', encoding="utf-8")
    run_git(path, "add", "-A")
    run_git(path, *GIT_ID, "commit", "-q", "-m", "add settings")
    result = runner.invoke(app, ["project", "check", str(path), "--gate", "configure"])
    assert result.exit_code == 1
    rows = [line.split() for line in result.output.splitlines() if line.startswith("  ")]
    [scan] = [row for row in rows if row[1] == "secret-scan"]
    assert scan[0] == "FAILED"
    assert "possible secrets" in result.output


def test_a_folder_without_configuration_says_how_to_get_one(
    tmp_path: Path, isolated_env: Path
) -> None:
    path = make_git_repo(tmp_path / "plain")
    result = runner.invoke(app, ["project", "check", str(path)])
    assert result.exit_code == 2
    assert "sads project scan" in result.output
    assert not (isolated_env / "sads.db").exists()  # no SADS database needed or created
