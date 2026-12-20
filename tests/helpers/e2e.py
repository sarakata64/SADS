"""Drive SADS as a user would: its CLI, its HTTP API, its processes.

Used by the end-to-end tests (``tests/e2e``) and the live mission (``tests/live``).
Everything goes in the caller's temporary directory; only processes started here are
ever stopped.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import psutil

from tests.conftest import make_git_repo


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def wait_for(what: str, check: Callable[[], Any], timeout: float, *procs: Proc) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        for proc in procs:
            proc.assert_alive()
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.2)


class Proc:
    """A long-running process started by this test, with its output in a file."""

    def __init__(self, name: str, argv: list[str], env: dict[str, str], logs: Path) -> None:
        self.name = name
        self.log = logs / f"{name}.log"
        self._out = self.log.open("wb")
        self.popen = subprocess.Popen(
            argv, env=env, cwd=logs, stdout=self._out, stderr=subprocess.STDOUT
        )

    def tree(self) -> list[psutil.Process]:
        try:
            parent = psutil.Process(self.popen.pid)
            return [parent, *parent.children(recursive=True)]
        except psutil.NoSuchProcess:
            return []

    def assert_alive(self) -> None:
        if self.popen.poll() is not None:
            raise AssertionError(f"{self.name} exited:\n{self.output()}")

    def output(self) -> str:
        self._out.flush()
        return self.log.read_text(encoding="utf-8", errors="replace")[-6000:]

    def kill(self) -> list[int]:
        """Hard kill of the whole process tree: no cleanup code runs."""
        tree = self.tree()
        for p in reversed(tree):
            with contextlib.suppress(psutil.NoSuchProcess):
                p.kill()
        psutil.wait_procs(tree, timeout=30)
        self.popen.wait(timeout=30)
        self._out.close()
        return [p.pid for p in tree]

    def stop(self) -> None:
        if self.popen.poll() is None:
            self.kill()
        elif not self._out.closed:
            self._out.close()


class Sads:
    """Drives SADS through its CLI and its HTTP API."""

    def __init__(self, base: Path) -> None:
        self.home = base / "home"
        self.logs = base / "logs"
        self.logs.mkdir(parents=True)
        self.token = secrets.token_urlsafe(24)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("SADS_")}
        self.env.update(SADS_HOME=str(self.home), SADS_API_TOKEN=self.token, PYTHONUTF8="1")
        self.procs: list[Proc] = []
        self.http: httpx.Client | None = None

    def cli(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            [sys.executable, "-m", "sads.cli", *args],
            env=self.env,
            cwd=self.logs,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=300,
            check=False,
        )
        if check and proc.returncode != 0:
            raise AssertionError(f"sads {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}")
        return proc

    def start(self, name: str, *args: str) -> Proc:
        proc = Proc(name, [sys.executable, *args], self.env, self.logs)
        self.procs.append(proc)
        return proc

    def serve(self) -> Proc:
        port = free_port()
        api = self.start("api", "-m", "sads.cli", "serve", "--port", str(port))
        self.http = httpx.Client(
            base_url=f"http://127.0.0.1:{port}/api/v1",
            headers={"authorization": f"Bearer {self.token}"},
            timeout=120,
        )

        def up() -> bool:
            try:
                return self.get("/health")["status"] == "ok"
            except httpx.HTTPError:
                return False

        wait_for("the API", up, 60, api)
        return api

    def get(self, path: str, **params: Any) -> Any:
        assert self.http is not None
        r = self.http.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        assert self.http is not None
        r = self.http.post(path, json=body or {})
        assert r.status_code < 300, f"POST {path}: {r.status_code} {r.text}"
        return r.json()

    def close(self) -> None:
        if self.http is not None:
            self.http.close()
        for proc in self.procs:
            proc.stop()


def calc_repo(path: Path) -> Path:
    project_yaml = {
        "version": 1,
        "name": "calc",
        "description": "A tiny calculator package (SADS end-to-end fixture).",
        "gates": {
            "unit": {
                "command": [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                "timeout_s": 120,
            }
        },
        "max_parallel_tasks": 2,
    }
    return make_git_repo(
        path,
        {
            "README.md": "# calc\n",
            "calc/__init__.py": "",
            "calc/add.py": "def add(a: int, b: int) -> int:\n    return a + b\n",
            "tests/test_add.py": (
                "import unittest\n\nfrom calc.add import add\n\n\n"
                "class AddTest(unittest.TestCase):\n"
                "    def test_add(self) -> None:\n"
                "        self.assertEqual(add(2, 3), 5)\n"
            ),
            ".sads/project.yaml": json.dumps(project_yaml, indent=2),
        },
    )
