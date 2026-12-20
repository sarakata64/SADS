from __future__ import annotations

import sys
import textwrap
import time
from pathlib import Path

import psutil
import pytest

from sads.execution.process import build_env, resolve_executable, run_process


def script(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "child.py"
    path.write_text(textwrap.dedent(body), encoding="utf-8")
    return path


async def test_streams_lines_and_captures_output(tmp_path: Path) -> None:
    child = script(
        tmp_path,
        """
        import sys
        data = sys.stdin.read()
        for i in range(3):
            print(f"line {i} {data}", flush=True)
        print("oops", file=sys.stderr)
        sys.exit(3)
        """,
    )
    seen: list[str] = []
    started: list[int] = []
    result = await run_process(
        [sys.executable, str(child)],
        cwd=tmp_path,
        on_stdout_line=seen.append,
        on_start=lambda pid, _ct: started.append(pid),
        stdin_text="hi",
        timeout_s=60,
    )
    assert seen == ["line 0 hi", "line 1 hi", "line 2 hi"]
    assert result.returncode == 3 and not result.ok
    assert "oops" in result.stderr
    assert started == [result.pid]


async def test_stdin_is_closed_when_unused(tmp_path: Path) -> None:
    child = script(tmp_path, "import sys\nprint(repr(sys.stdin.read()))\n")
    result = await run_process([sys.executable, str(child)], cwd=tmp_path, timeout_s=60)
    assert result.ok and result.stdout.strip() == "''"


async def test_timeout_kills_the_whole_tree(tmp_path: Path) -> None:
    child = script(
        tmp_path,
        """
        import subprocess, sys, time
        sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        print(sub.pid, flush=True)
        time.sleep(120)
        """,
    )
    pids: list[str] = []
    started = time.monotonic()
    result = await run_process(
        [sys.executable, str(child)], cwd=tmp_path, timeout_s=3, on_stdout_line=pids.append
    )
    assert result.timed_out and time.monotonic() - started < 30
    grandchild = int(pids[0])
    deadline = time.monotonic() + 10
    while psutil.pid_exists(grandchild) and time.monotonic() < deadline:
        try:
            if psutil.Process(grandchild).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.2)
    alive = psutil.pid_exists(grandchild)
    if alive:
        try:
            alive = psutil.Process(grandchild).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            alive = False
    assert not alive


async def test_idle_timeout(tmp_path: Path) -> None:
    child = script(tmp_path, "import time\nprint('start', flush=True)\ntime.sleep(60)\n")
    result = await run_process(
        [sys.executable, str(child)], cwd=tmp_path, timeout_s=60, idle_timeout_s=2
    )
    assert result.idle_timed_out and not result.timed_out


def test_env_is_an_allow_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOME_API_KEY", "should-not-leak")
    monkeypatch.setenv("WANTED_VAR", "yes")
    env = build_env(inherit=["WANTED_VAR"])
    assert "SOME_API_KEY" not in env
    assert env["WANTED_VAR"] == "yes"
    assert any(k.upper() == "PATH" for k in env)
    assert build_env({"X": "1"})["X"] == "1"


def test_resolve_executable(tmp_path: Path) -> None:
    assert Path(resolve_executable("git")).is_file()
    with pytest.raises(FileNotFoundError):
        resolve_executable("definitely-not-a-program-sads")
    wrapper = tmp_path / ("gradlew.bat" if sys.platform == "win32" else "gradlew")
    wrapper.write_text("echo", encoding="utf-8")
    assert resolve_executable("./gradlew", tmp_path) == str(wrapper)
