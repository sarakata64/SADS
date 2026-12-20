"""The Docker image: built from this tree, run on a fresh volume, used through its API.

``uv run pytest -m packaging tests/packaging/test_docker.py``. Only the container and
the volume this test creates are removed afterwards.
"""

from __future__ import annotations

import secrets
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from tests.conftest import make_git_repo
from tests.helpers.e2e import free_port
from tests.packaging.test_install import REPO_ROOT, docker_available

IMAGE = "sads:packaging-test"
pytestmark = [
    pytest.mark.packaging,
    pytest.mark.skipif(not docker_available(), reason="needs a running Docker engine"),
]


def docker(*args: str, check: bool = True, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["docker", *args], capture_output=True, text=True, encoding="utf-8", timeout=timeout
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)}:\n{proc.stdout}\n{proc.stderr}")
    return proc


@pytest.fixture(scope="module")
def image() -> str:
    docker("build", "-f", "docker/Dockerfile", "-t", IMAGE, str(REPO_ROOT), timeout=1800)
    return IMAGE


@pytest.fixture
def volume() -> Iterator[str]:
    name = f"sads-test-{secrets.token_hex(4)}"
    docker("volume", "create", name)
    try:
        yield name
    finally:
        docker("volume", "rm", "-f", name, check=False)


def test_image_runs_initialises_serves_and_backs_up(
    image: str, volume: str, tmp_path: Path
) -> None:
    repo = make_git_repo(tmp_path / "repos" / "shop", {"README.md": "# shop\n"})
    init = docker("run", "--rm", "-v", f"{volume}:/data", image, "init")
    assert "SADS home: /data" in init.stdout

    port = free_port()
    name = f"sads-test-api-{secrets.token_hex(4)}"
    docker(
        "run",
        "-d",
        "--name",
        name,
        "-p",
        f"127.0.0.1:{port}:8765",
        "-v",
        f"{volume}:/data",
        "-v",
        f"{repo.parent}:/repos",
        image,
    )
    try:
        assert docker("exec", name, "id", "-u").stdout.strip() == "10001"  # not root
        token = docker("exec", name, "sads", "token", "show").stdout.strip()
        assert len(token) >= 32
        headers = {"authorization": f"Bearer {token}"}
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 60
        while True:
            try:
                health = httpx.get(f"{base}/api/v1/health", headers=headers)
                break
            except httpx.HTTPError:
                assert time.monotonic() < deadline, docker("logs", name).stdout
                time.sleep(0.5)
        assert health.json()["status"] == "ok"
        assert httpx.get(f"{base}/api/v1/health").status_code == 401
        index = httpx.get(f"{base}/")
        assert "<title>SADS</title>" in index.text
        assert index.headers["x-content-type-options"] == "nosniff"

        # A mounted repository is registered and a mission created, as in normal use.
        docker("exec", name, "git", "config", "--global", "--add", "safe.directory", "*")
        added = docker("exec", name, "sads", "project", "add", "/repos/shop", "--accept-proposal")
        assert "registered project 'shop'" in added.stdout
        mission = httpx.post(
            f"{base}/api/v1/projects/shop/missions",
            headers=headers,
            json={"goal": "Describe the shop in the README"},
        )
        assert mission.status_code == 201, mission.text

        # The healthcheck declared in the image reports healthy.
        deadline = time.monotonic() + 90
        while docker("inspect", "-f", "{{.State.Health.Status}}", name).stdout.strip() != "healthy":
            assert time.monotonic() < deadline, "container never became healthy"
            time.sleep(2)

        # Backups work inside the container while the API runs.
        backup = docker("exec", name, "sads", "backup", "create", "--output", "/data/b.zip")
        assert "not included: the API token" in backup.stdout
        verified = docker("exec", name, "sads", "backup", "verify", "/data/b.zip")
        assert verified.stdout.startswith("ok:")
    finally:
        docker("rm", "-f", name, check=False)
