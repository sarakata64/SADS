"""Install scripts, run on clean environments.

``uv run pytest -m packaging tests/packaging``. Each test works on a fresh copy of the
source tree (tracked and new files only: no ``.venv``, ``node_modules`` or build output)
with its own uv tool directory and ``SADS_HOME``, so nothing installed on the machine is
used or changed. The Linux script runs in a new ``python:3.12-slim`` container.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from tests.helpers.e2e import free_port

REPO_ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.packaging


def source_copy(dest: Path) -> Path:
    """The source tree as a fresh clone would have it, plus files not committed yet."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    for rel in filter(None, listed.split("\0")):
        src = REPO_ROOT / rel
        if not src.is_file():  # deleted in the working tree
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    return dest


def clean_env(tmp_path: Path) -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("SADS_", "UV_TOOL", "VIRTUAL_ENV"))
    }
    env.update(
        SADS_HOME=str(tmp_path / "home"),
        UV_TOOL_DIR=str(tmp_path / "uv-tools"),
        UV_TOOL_BIN_DIR=str(tmp_path / "uv-bin"),
    )
    return env


def serve_and_probe(sads: Path, env: dict[str, str], cwd: Path, *, dashboard: bool) -> None:
    token = subprocess.run(
        [str(sads), "token", "show"], env=env, capture_output=True, text=True, check=True
    ).stdout.strip()
    port = free_port()
    log = (cwd / "serve.log").open("wb")
    server = subprocess.Popen(
        [str(sads), "serve", "--port", str(port)],
        env=env,
        cwd=cwd,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        # The first start after installing compiles every module (and, on Windows, the
        # antivirus scans each new file): allow for a slow cold start.
        deadline = time.monotonic() + 180
        while True:
            try:
                health = httpx.get(
                    f"{base}/api/v1/health", headers={"authorization": f"Bearer {token}"}
                )
                break
            except httpx.HTTPError:
                output = (cwd / "serve.log").read_text(encoding="utf-8", errors="replace")
                assert server.poll() is None, f"sads serve exited:\n{output}"
                assert time.monotonic() < deadline, f"sads serve did not start:\n{output}"
                time.sleep(0.3)
        assert health.status_code == 200 and health.json()["status"] == "ok", health.text
        assert httpx.get(f"{base}/api/v1/health").status_code == 401
        index = httpx.get(f"{base}/")
        if dashboard:
            assert index.status_code == 200 and "<title>SADS</title>" in index.text
            assert "default-src 'self'" in index.headers["content-security-policy"]
    finally:
        server.terminate()
        server.wait(timeout=30)
        log.close()


@pytest.mark.skipif(sys.platform != "win32", reason="install.ps1 is the Windows installer")
def test_install_ps1_on_a_clean_tree(tmp_path: Path) -> None:
    tree = source_copy(tmp_path / "SADS")
    env = clean_env(tmp_path)
    script = tree / "scripts" / "install.ps1"
    argv = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]

    first = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=1800, check=False)
    assert first.returncode == 0, first.stdout + first.stderr
    assert "SADS is installed." in first.stdout
    assert f"Add {tmp_path / 'uv-bin'} to your PATH" in first.stdout
    sads = tmp_path / "uv-bin" / "sads.exe"
    assert (tree / "dashboard" / "dist" / "index.html").is_file()
    assert (tmp_path / "home" / "sads.db").is_file()
    assert (tmp_path / "home" / "config" / "api_token").is_file()
    version = subprocess.run([str(sads), "version"], env=env, capture_output=True, text=True)
    assert version.stdout.strip() == "0.1.0"
    serve_and_probe(sads, env, tmp_path, dashboard=True)

    # Running it again upgrades in place and keeps the data and the token.
    token = (tmp_path / "home" / "config" / "api_token").read_text(encoding="utf-8")
    again = subprocess.run(
        [*argv, "-NoDashboard"], env=env, capture_output=True, text=True, timeout=900, check=False
    )
    assert again.returncode == 0, again.stdout + again.stderr
    assert (tmp_path / "home" / "config" / "api_token").read_text(encoding="utf-8") == token


def test_install_ps1_refuses_missing_prerequisites(tmp_path: Path) -> None:
    if sys.platform != "win32":
        pytest.skip("install.ps1 is the Windows installer")
    tree = source_copy(tmp_path / "SADS")
    env = clean_env(tmp_path)
    git_dir = str(Path(shutil.which("git") or "git").parent)
    # A PATH with git but without uv (powershell itself stays reachable).
    system = os.environ.get("SYSTEMROOT", r"C:\Windows")
    env["PATH"] = os.pathsep.join(
        [git_dir, rf"{system}\System32", rf"{system}\System32\WindowsPowerShell\v1.0"]
    )
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(tree / "scripts" / "install.ps1"),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 1
    assert "uv is required" in proc.stdout
    assert not (tmp_path / "home").exists()


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not docker_available(), reason="needs a running Docker engine")
def test_install_sh_in_a_clean_linux_container(tmp_path: Path) -> None:
    tree = source_copy(tmp_path / "SADS")
    # git and uv are prerequisites the script checks but never installs: the container
    # gets them first, from Debian and PyPI. Node is absent, so the dashboard is skipped.
    script = """
set -e
apt-get update -qq >/dev/null && apt-get install -y -qq git >/dev/null
pip install -q --root-user-action=ignore uv
useradd -m tester && cp -r /src /home/tester/SADS && chown -R tester /home/tester/SADS
su tester -c 'cd /home/tester/SADS && sh scripts/install.sh' > /tmp/install.log 2>&1 \
    || { cat /tmp/install.log; exit 1; }
cat /tmp/install.log
su tester -c '~/.local/bin/sads version'
su tester -c 'sh /home/tester/SADS/scripts/install.sh --no-dashboard' > /dev/null
su tester -c '~/.local/bin/sads health'
"""
    proc = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{tree}:/src:ro",
            "python:3.12-slim",
            "sh",
            "-c",
            script,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=1800,
        check=False,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "Node.js not found: the dashboard is skipped" in out
    assert "SADS is installed." in out
    assert "\n0.1.0\n" in out
    assert "schema: 0006 (head 0006)" in out
