"""The observability stack for real: Prometheus, Alertmanager and Grafana in Docker, reading
a real SADS API, and an alert going back through SADS to a webhook.

``uv run pytest -m packaging tests/packaging/test_observability.py``. The stack runs from a
copy of ``docker/observability`` with its own compose project name and free ports, so a
stack the person already runs is not touched. Only that project's containers and volumes
are removed afterwards; the images stay (they are the ones the compose file names).
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from tests.helpers.e2e import Sads, free_port, wait_for
from tests.helpers.webhook import webhook_receiver
from tests.packaging.test_install import REPO_ROOT, docker_available

pytestmark = [
    pytest.mark.packaging,
    pytest.mark.skipif(not docker_available(), reason="needs a running Docker engine"),
]
OBS = REPO_ROOT / "docker" / "observability"


def compose(
    project: str, folder: Path, env: dict[str, str], *args: str, timeout: int = 600
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["docker", "compose", "-p", project, "-f", str(folder / "compose.yaml"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"docker compose {' '.join(args)}:\n{proc.stdout}\n{proc.stderr}")
    return proc


def poll(what: str, check: Callable[[], Any], timeout: float = 180) -> Any:
    """Like wait_for, for services that refuse connections while they start."""

    def safe() -> Any:
        try:
            return check()
        except (httpx.HTTPError, KeyError, IndexError, ValueError):
            return None

    deadline = time.monotonic() + timeout
    while True:
        value = safe()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(2)


def stack_copy(folder: Path, api_port: int, ports: dict[int, int]) -> None:
    """The real files, pointed at the test's SADS and given faster timings."""
    shutil.copytree(OBS, folder)
    target = f"host.docker.internal:{api_port}"
    prom = yaml.safe_load((folder / "prometheus.yml").read_text(encoding="utf-8"))
    prom["global"] = {"scrape_interval": "5s", "evaluation_interval": "5s"}
    prom["scrape_configs"][0]["static_configs"][0]["targets"] = [target]
    (folder / "prometheus.yml").write_text(yaml.safe_dump(prom), encoding="utf-8")

    rules = yaml.safe_load((folder / "alerts.yml").read_text(encoding="utf-8"))
    rules["groups"][0]["rules"].append(
        {
            "alert": "SadsStackTest",
            "expr": "sads_info == 1",
            "labels": {"severity": "info"},
            "annotations": {"summary": "The test stack reads SADS"},
        }
    )
    (folder / "alerts.yml").write_text(yaml.safe_dump(rules), encoding="utf-8")

    manager = yaml.safe_load((folder / "alertmanager.yml").read_text(encoding="utf-8"))
    manager["route"].update(group_wait="1s", group_interval="5s")
    hook = manager["receivers"][0]["webhook_configs"][0]
    hook["url"] = hook["url"].replace("host.docker.internal:8765", target)
    (folder / "alertmanager.yml").write_text(yaml.safe_dump(manager), encoding="utf-8")

    text = (folder / "compose.yaml").read_text(encoding="utf-8")
    for inside, outside in ports.items():
        text, n = re.subn(rf"127\.0\.0\.1:{inside}:{inside}", f"127.0.0.1:{outside}:{inside}", text)
        assert n == 1, inside
    (folder / "compose.yaml").write_text(text, encoding="utf-8")


def test_prometheus_alertmanager_and_grafana_work_with_sads(tmp_path: Path) -> None:
    sads = Sads(tmp_path / "sads")
    project = f"sads-obs-test-{secrets.token_hex(3)}"
    folder = tmp_path / "observability"
    env = dict(os.environ)
    started = False
    try:
        sads.cli("init")
        api = sads.serve()
        assert sads.http is not None
        api_port = int(str(sads.http.base_url).split(":")[2].split("/")[0])
        ports = {9090: free_port(), 9093: free_port(), 3000: free_port()}
        stack_copy(folder, api_port, ports)
        token_file = tmp_path / "api_token"
        token_file.write_text(sads.token, encoding="ascii")  # no newline, no BOM
        env["SADS_TOKEN_FILE"] = str(token_file)

        with webhook_receiver() as hook:
            sads.env["SADS_TEST_HOOK"] = hook.url
            sads.cli(
                "notify", "add", "team", "--kind", "json", "--url-ref", "env://SADS_TEST_HOOK",
                "--event", "problems",
            )  # fmt: skip
            sads.cli("notify", "test", "team")  # the cursor starts here: no history is sent
            scheduler = sads.start("scheduler", "-m", "sads.cli", "run")

            started = True
            compose(project, folder, env, "up", "-d")
            prom = f"http://127.0.0.1:{ports[9090]}"
            grafana = f"http://127.0.0.1:{ports[3000]}"

            # Prometheus reads SADS with the token, and finds its figures.
            def target_up() -> bool:
                targets = httpx.get(f"{prom}/api/v1/targets", timeout=5).json()
                return bool(targets["data"]["activeTargets"][0]["health"] == "up")

            poll("Prometheus to read SADS", target_up)
            value = httpx.get(f"{prom}/api/v1/query", params={"query": "sads_info"}).json()
            assert value["data"]["result"][0]["value"][1] == "1"
            groups = httpx.get(f"{prom}/api/v1/rules").json()["data"]["groups"]
            rules = [r for g in groups for r in g["rules"]]
            assert len(rules) == 7 and all(r["health"] == "ok" for r in rules)

            # The alert goes Prometheus -> Alertmanager -> SADS -> the webhook.
            def alert_received() -> dict[str, Any] | None:
                for body in hook.received:
                    if body.get("kind") == "alert.firing":
                        return body
                return None

            wait_for("the alert to reach the webhook", alert_received, 180, api, scheduler)
            body = alert_received()
            assert body is not None
            assert body["title"] == "Alert: SadsStackTest"
            assert body["text"] == "The test stack reads SADS"

            # Grafana: up, with the SADS dashboard and a working data source.
            poll("Grafana", lambda: httpx.get(f"{grafana}/api/health").json()["database"] == "ok")
            found = httpx.get(f"{grafana}/api/search", params={"query": "SADS"}).json()
            assert any(d["type"] == "dash-db" for d in found)
            health = httpx.get(f"{grafana}/api/datasources/uid/sads-prometheus/health").json()
            assert health["status"] == "OK", health
    finally:
        if started:
            compose(project, folder, env, "down", "-v", timeout=300)
        sads.close()
