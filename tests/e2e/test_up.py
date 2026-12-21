"""``sads up`` and ``sads open`` as a user runs them: real processes, a real browser link.

The browser is never opened here (``--no-browser`` / ``--print``); the one-time link the
commands print is exchanged over HTTP exactly as the dashboard does.
"""

from __future__ import annotations

import contextlib
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import httpx
import psutil
import pytest

from tests.helpers.e2e import Sads, free_port, wait_for

LINK = re.compile(r"(http://127\.0\.0\.1:\d+)/#/login/([A-Za-z0-9_-]+)")


@pytest.fixture
def sads(tmp_path: Path) -> Iterator[Sads]:
    driver = Sads(tmp_path)
    try:
        yield driver
    finally:
        driver.close()


def exchange(base: str, code: str) -> httpx.Response:
    return httpx.post(f"{base}/api/v1/auth/exchange", json={"code": code}, timeout=30)


def test_up_starts_everything_and_signs_in_with_a_one_time_link(sads: Sads) -> None:
    port = free_port()
    sads.env["SADS_API_PORT"] = str(port)
    up = sads.start("up", "-m", "sads.cli", "up", "--no-browser")
    match = wait_for("the sign-in link", lambda: LINK.search(up.output()), 180, up)
    base, code = match.group(1), match.group(2)
    assert base == f"http://127.0.0.1:{port}"

    signed_in = exchange(base, code)
    assert signed_in.status_code == 200
    assert signed_in.json()["token"] == sads.token
    assert exchange(base, code).status_code == 401  # works once

    headers = {"authorization": f"Bearer {sads.token}"}

    def scheduler_up() -> bool:
        health = httpx.get(f"{base}/api/v1/health", headers=headers, timeout=30).json()
        return bool(health["services"]["scheduler"]["ok"])

    wait_for("the scheduler heartbeat", scheduler_up, 120, up)
    # (on Windows a venv's python.exe is a launcher with the real interpreter as a child)
    commands = {c for p in up.tree()[1:] for c in ("serve", "run") if c in p.cmdline()}
    assert commands == {"serve", "run"}

    # A second 'sads up' starts nothing new: it reuses both and only prints a link.
    again = sads.cli("up", "--no-browser")
    assert "API already running" in again.stdout
    assert "a scheduler is already running" in again.stdout
    assert exchange(base, LINK.search(again.stdout).group(2)).status_code == 200  # type: ignore[union-attr]

    opened = sads.cli("open", "--print")
    assert exchange(base, LINK.search(opened.stdout).group(2)).status_code == 200  # type: ignore[union-attr]


def test_open_without_a_running_api_says_how_to_start_it(sads: Sads) -> None:
    sads.env["SADS_API_PORT"] = str(free_port())
    sads.cli("init")
    result = sads.cli("open", "--print", check=False)
    assert result.returncode == 1
    assert "sads up" in result.stderr


def test_stop_ends_the_children_and_their_own_children(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sads import cli_desktop

    monkeypatch.setattr(cli_desktop, "STOP_GRACE_S", 0.5)
    nested = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']); time.sleep(120)"
    children = [("a", subprocess.Popen([sys.executable, "-c", nested])) for _ in range(2)]
    tree: list[psutil.Process] = []
    for _name, popen in children:
        parent = psutil.Process(popen.pid)
        wait_for("the grandchild", lambda p=parent: p.children(), 30)  # type: ignore[misc]
        tree += [parent, *parent.children(recursive=True)]
    cli_desktop._stop(children)
    assert not [p for p in tree if p.is_running() and p.status() != psutil.STATUS_ZOMBIE]


def test_up_in_the_background_writes_a_log_and_down_stops_it(sads: Sads, tmp_path: Path) -> None:
    sads.env["SADS_API_PORT"] = str(free_port())
    log = tmp_path / "logs" / "up.log"
    up = sads.start("up-bg", "-m", "sads.cli", "up", "--no-browser", "--log-file", str(log))

    def link_in_log() -> bool:
        return log.is_file() and bool(
            LINK.search(log.read_text(encoding="utf-8", errors="replace"))
        )

    wait_for("the sign-in link in the log", link_in_log, 180, up)
    tree = up.tree()
    status = sads.cli("service", "status")
    assert "sads up:         running" in status.stdout

    stopped = sads.cli("down")
    assert "stopped 'sads up'" in stopped.stdout
    _gone, alive = psutil.wait_procs(tree, timeout=60)
    assert not [p for p in alive if p.status() != psutil.STATUS_ZOMBIE]
    assert "no 'sads up' is running" in sads.cli("down").stdout
    assert not (sads.home / "up.pid").exists()


def test_up_starts_the_scheduler_again_when_it_dies(sads: Sads) -> None:
    sads.env["SADS_API_PORT"] = str(free_port())
    up = sads.start("up-supervised", "-m", "sads.cli", "up", "--no-browser")
    wait_for("the sign-in link", lambda: LINK.search(up.output()), 180, up)

    def schedulers() -> list[psutil.Process]:
        found = []
        for p in up.tree()[1:]:
            with contextlib.suppress(psutil.Error):
                if "run" in p.cmdline():
                    found.append(p)
        return found

    first = wait_for("the scheduler process", schedulers, 60, up)
    for p in first:
        with contextlib.suppress(psutil.Error):
            p.kill()
    wait_for("the restart message", lambda: "starting it again" in up.output(), 60, up)
    again = wait_for(
        "a new scheduler process",
        lambda: [p for p in schedulers() if p.pid not in {q.pid for q in first}],
        60,
        up,
    )
    assert again
