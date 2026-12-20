"""GateRunner: real processes, real logs, real hashes."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from sads.core.enums import GateStatus
from sads.projects.config import GateSpec
from sads.quality.gates import (
    SECRET_SCAN_GATE,
    GateRunner,
    docker_argv,
    failure_report,
    gate_env,
    mask,
)
from sads.vcs.git import run_git
from tests.conftest import GIT_ID, make_git_repo


def py(code: str, **kw: object) -> GateSpec:
    return GateSpec.model_validate({"command": ["python", "-c", code], **kw})


@pytest.fixture
def runner(tmp_path: Path) -> GateRunner:
    return GateRunner(tmp_path / "logs")


async def test_passing_gate_records_evidence(runner: GateRunner, tmp_path: Path) -> None:
    out = await runner.run("unit", py("print('42 passed')"), tmp_path, "c" * 40, scope="t1")
    assert out.status is GateStatus.PASSED and out.exit_code == 0 and out.passed
    data = out.log_path.read_bytes()
    assert b"42 passed" in data and b"# commit " + b"c" * 40 in data
    assert out.log_sha256 == hashlib.sha256(data).hexdigest()
    assert out.log_path.is_relative_to(tmp_path / "logs" / "gates" / "t1")


async def test_failing_gate(runner: GateRunner, tmp_path: Path) -> None:
    code = "import sys; print('boom', file=sys.stderr); sys.exit(3)"
    out = await runner.run("unit", py(code), tmp_path, "c" * 40, scope="t1")
    assert out.status is GateStatus.FAILED and out.exit_code == 3
    assert out.detail == "exit code 3"
    report = failure_report([out])
    assert "gate 'unit' failed (exit code 3)" in report and "boom" in report


async def test_missing_tool_is_skipped_never_passed(runner: GateRunner, tmp_path: Path) -> None:
    spec = GateSpec(command=["sads-no-such-tool-xyz", "--check"])
    out = await runner.run("lint", spec, tmp_path, "c" * 40, scope="t1")
    assert out.status is GateStatus.SKIPPED and not out.passed
    assert "tool not installed" in out.detail


async def test_timeout_fails(runner: GateRunner, tmp_path: Path) -> None:
    spec = py("import time; time.sleep(30)", timeout_s=1)
    out = await runner.run("slow", spec, tmp_path, "c" * 40, scope="t1")
    assert out.status is GateStatus.FAILED and out.detail == "timed out after 1s"
    assert out.duration_s < 20


async def test_injected_values_are_masked(
    runner: GateRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GATE_TOKEN", "tok-1234567890")
    monkeypatch.setenv("SOURCE_VALUE", "ref-abcdefghij")
    monkeypatch.setenv("NOT_PASSED", "hidden-host-value")
    code = (
        "import os; print(os.environ['GATE_TOKEN'], os.environ['DB_PASS'],"
        " os.environ.get('NOT_PASSED'))"
    )
    spec = py(code, env=["GATE_TOKEN", "DB_PASS=env://SOURCE_VALUE"])
    out = await runner.run("it", spec, tmp_path, "c" * 40, scope="t1")
    assert out.passed, out.log_path.read_text(encoding="utf-8")
    log = out.log_path.read_text(encoding="utf-8")
    assert "tok-1234567890" not in log and "ref-abcdefghij" not in log
    assert "*** *** None" in log  # undeclared host variables never reach the gate


async def test_bad_env_reference_fails_the_gate(runner: GateRunner, tmp_path: Path) -> None:
    out = await runner.run("it", py("pass", env=["X=vault://k"]), tmp_path, "c" * 40, scope="t")
    assert out.status is GateStatus.FAILED and "environment error" in out.detail


def test_gate_env_rejects_malformed_entries() -> None:
    with pytest.raises(ValueError, match="invalid gate env entry"):
        gate_env(py("pass", env=["1BAD"]))


def test_mask_prefers_longest() -> None:
    assert mask("abc abcdef", ["abc", "abcdef"]) == "*** ***"


def test_docker_argv_has_no_network_unless_the_gate_asks(tmp_path: Path) -> None:
    offline = GateSpec(command=["npm", "test"], docker_image="node:22", env=["A"])
    argv = docker_argv(offline, tmp_path, ["A"])
    assert argv[:2] == ["docker", "run"] and "--privileged" not in argv
    assert argv[argv.index("--network") + 1] == "none"
    assert argv[argv.index("-e") + 1] == "A"
    assert argv[-3:] == ["node:22", "npm", "test"]
    online = GateSpec(command=["npm", "test"], docker_image="node:22", network=True)
    assert "--network" not in docker_argv(online, tmp_path, [])


def _docker_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        probe = subprocess.run(
            ["docker", "image", "inspect", "alpine:latest"], capture_output=True, timeout=20
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


@pytest.mark.skipif(not _docker_ready(), reason="docker daemon or alpine:latest not available")
async def test_gate_in_docker_without_network(runner: GateRunner, tmp_path: Path) -> None:
    (tmp_path / "marker.txt").write_text("inside\n", encoding="utf-8")
    spec = GateSpec(
        command=["sh", "-c", "cat marker.txt && ! wget -q -T 3 -O- http://example.com"],
        docker_image="alpine:latest",
        network=False,
        timeout_s=120,
    )
    out = await runner.run("container", spec, tmp_path, "c" * 40, scope="t1")
    assert out.passed, out.log_path.read_text(encoding="utf-8")
    assert "inside" in out.log_path.read_text(encoding="utf-8")


async def test_run_all_scans_only_the_change(runner: GateRunner, tmp_path: Path) -> None:
    fake = "ghp" + "_" + "Zx81" * 10
    repo = make_git_repo(tmp_path / "r", {"old.py": f"T = '{fake}'\n"})  # pre-existing
    base = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "new.py").write_text("X = 1\n", encoding="utf-8")
    run_git(repo, "add", "new.py")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "new")
    head = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    outcomes = await runner.run_all({"unit": py("pass")}, repo, head, base, scope="t1")
    assert [(o.gate, o.status) for o in outcomes] == [
        (SECRET_SCAN_GATE, GateStatus.PASSED),
        ("unit", GateStatus.PASSED),
    ]
    (repo / "new.py").write_text(f"X = '{fake}'\n", encoding="utf-8")
    run_git(repo, "add", "new.py")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "leak")
    head = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    scan = await runner.secret_scan(repo, head, base, scope="t1")
    assert scan.status is GateStatus.FAILED and scan.detail == "1 possible secrets"
    log = scan.log_path.read_text(encoding="utf-8")
    assert "new.py:1: GitHub token" in log and fake not in log
