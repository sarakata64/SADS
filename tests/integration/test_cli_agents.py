from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from sads.cli import app
from sads.core.settings import Settings
from sads.providers.config import load_providers, providers_path
from tests.conftest import make_git_repo
from tests.helpers.cli_doubles import install_fake_claude

runner = CliRunner()


def run(*args: str, input: str | None = None) -> str:
    result = runner.invoke(app, list(args), input=input)
    assert result.exit_code == 0, result.output
    return result.output


def use_fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the 'claude' provider written by init-claude at the test double."""
    launcher = install_fake_claude(tmp_path / "bin")
    home = Settings().home
    path = providers_path(home)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["providers"]["claude"]["command"] = str(launcher)
    data["providers"]["claude"]["inherit_env"] = [
        "FAKE_CLAUDE_SCENARIO",
        "FAKE_CLAUDE_PLAN",
        "FAKE_CLAUDE_RECORD",
    ]
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "argv.json"))


def test_provider_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run("init")
    assert "no providers configured" in run("provider", "list")
    assert "wrote" in run("provider", "init-claude")
    again = runner.invoke(app, ["provider", "init-claude"])
    assert again.exit_code == 1 and "already exists" in again.output
    config = load_providers(Settings().home)
    assert config.providers["claude"].type == "claude_code"
    assert set(config.providers["claude"].models) == {"opus", "sonnet", "haiku"}

    listing = run("provider", "list")
    assert "claude  [claude_code, cloud, enabled]" in listing and "unverified" in listing

    use_fake_claude(tmp_path, monkeypatch)
    assert "claude/haiku: ok" in run("provider", "test", "claude", "--model", "haiku")
    assert "live-verified" in run("provider", "list")
    missing = runner.invoke(app, ["provider", "test", "nope"])
    assert missing.exit_code == 1 and "no provider 'nope'" in missing.output


def test_secret_set_uses_the_keychain(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyring

    stored: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: stored.__setitem__((s, n), v))
    output = run("secret", "set", "openai", input="s3cret-value\ns3cret-value\n")
    assert stored == {("sads", "openai"): "s3cret-value"}
    assert "s3cret-value" not in output and "secret://openai" in output


def test_mission_plan_auto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run("init")
    run("provider", "init-claude")
    use_fake_claude(tmp_path, monkeypatch)
    repo = make_git_repo(
        tmp_path / "svc",
        {"pyproject.toml": "[tool.ruff]\n", "tests/test_x.py": "def test(): pass\n"},
    )
    run("project", "add", str(repo), "--accept-proposal")
    mission_id = run("mission", "create", "svc", "Add a health endpoint").strip()
    plan = {"tasks": [{"key": "api", "role": "backend-engineer", "title": "Add /health"}]}
    monkeypatch.setenv("FAKE_CLAUDE_SCENARIO", "plan")
    monkeypatch.setenv("FAKE_CLAUDE_PLAN", json.dumps(plan))
    output = run("mission", "plan-auto", mission_id)
    assert "backend-engineer" in output and "sads mission approve" in output
    assert '"status": "awaiting_plan_approval"' in run("mission", "show", mission_id)


@pytest.mark.parametrize(
    ("env", "args", "expected"), [("5", [], 5), ("5", ["--max-concurrency", "3"], 3)]
)
def test_run_takes_concurrency_from_settings_unless_given(
    tmp_path: Path, env: str, args: list[str], expected: int
) -> None:
    import os
    import subprocess
    import sys

    environ = {k: v for k, v in os.environ.items() if not k.startswith("SADS_")}
    environ.update(SADS_HOME=str(tmp_path / "home"), SADS_MAX_CONCURRENCY=env, PYTHONUTF8="1")
    subprocess.run(
        [sys.executable, "-m", "sads.cli", "init"],
        env=environ,
        check=True,
        capture_output=True,
        cwd=tmp_path,
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "sads.cli", "run", *args],
        env=environ,
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()
    finally:
        proc.kill()
        proc.wait(timeout=30)
        if proc.stdout:
            proc.stdout.close()
    assert f"(up to {expected} tasks at once)" in line, line
