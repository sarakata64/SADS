"""Run external programs (agent CLIs, gate commands) safely.

* Arguments are a list; there is never a shell.
* stdin is closed, so a CLI never waits for input.
* stdout lines are streamed to a callback as they arrive, and stdout/stderr are
  captured with a size cap.
* A wall-clock timeout and an idle-output timeout kill the **whole process tree**. On
  Windows, launchers such as ``python.exe`` in a venv or ``npm.cmd`` start the real
  program as a child.
* The environment is built from an allow-list, so secrets in the parent environment
  are not inherited unless explicitly passed.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import psutil

# Variables a child process needs to function on Windows/Linux. Everything else must be
# passed explicitly.
BASE_ENV_ALLOWLIST = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "COMMONPROGRAMFILES",
    "USERNAME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TERM",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
    "OS",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_CACHE_HOME",
    "XDG_RUNTIME_DIR",
)

MAX_CAPTURE = 2_000_000  # characters kept per stream


@dataclass
class ProcessResult:
    argv: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False
    idle_timed_out: bool = False
    pid: int | None = None
    pid_create_time: float | None = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not (self.timed_out or self.idle_timed_out)


def build_env(
    extra: Mapping[str, str] | None = None, *, inherit: Sequence[str] = ()
) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in (*BASE_ENV_ALLOWLIST, *inherit):
        for candidate in (key, key.upper(), key.lower()):
            if candidate in os.environ:
                env[candidate] = os.environ[candidate]
                break
    env.update(extra or {})
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def resolve_executable(name: str, cwd: Path | None = None) -> str:
    """Find ``name`` like a shell would (PATHEXT on Windows), including ``./gradlew``."""
    if name.startswith(("./", ".\\")) and cwd is not None:
        local = cwd / name[2:]
        if sys.platform == "win32":
            for ext in (".bat", ".cmd", ".exe"):
                if local.with_name(local.name + ext).is_file():
                    return str(local.with_name(local.name + ext))
        if local.is_file():
            return str(local)
    found = shutil.which(name)
    if found is None:
        raise FileNotFoundError(f"executable not found: {name}")
    return found


def kill_tree(pid: int, timeout: float = 10.0) -> None:
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    procs = [parent, *parent.children(recursive=True)]
    for proc in reversed(procs):
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            proc.kill()
    psutil.wait_procs(procs, timeout=timeout)


async def run_process(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    timeout_s: float = 3600,
    idle_timeout_s: float | None = None,
    on_stdout_line: Callable[[str], None] | None = None,
    on_start: Callable[[int, float], None] | None = None,
    stdin_text: str | None = None,
) -> ProcessResult:
    argv = [resolve_executable(argv[0], cwd), *argv[1:]]
    started = time.monotonic()
    creationflags = 0
    if sys.platform == "win32":
        import subprocess

        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=dict(env) if env is not None else build_env(),
        stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=creationflags,
        limit=16 * 1024 * 1024,  # stream-json lines can be large
    )
    create_time: float | None = None
    with contextlib.suppress(psutil.Error):
        create_time = psutil.Process(proc.pid).create_time()
    if on_start is not None:
        on_start(proc.pid, create_time or 0.0)

    out_parts: list[str] = []
    err_parts: list[str] = []
    sizes = {"out": 0, "err": 0}
    last_output = time.monotonic()

    def keep(parts: list[str], key: str, text: str) -> None:
        if sizes[key] < MAX_CAPTURE:
            parts.append(text[: MAX_CAPTURE - sizes[key]])
            sizes[key] += len(text)

    async def pump_stdout() -> None:
        nonlocal last_output
        assert proc.stdout is not None
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                return
            last_output = time.monotonic()
            line = raw.decode("utf-8", errors="replace")
            keep(out_parts, "out", line)
            if on_stdout_line is not None:
                on_stdout_line(line.rstrip("\r\n"))

    async def pump_stderr() -> None:
        nonlocal last_output
        assert proc.stderr is not None
        while True:
            chunk = await proc.stderr.read(65536)
            if not chunk:
                return
            last_output = time.monotonic()
            keep(err_parts, "err", chunk.decode("utf-8", errors="replace"))

    if stdin_text is not None and proc.stdin is not None:
        proc.stdin.write(stdin_text.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()

    pumps = asyncio.gather(pump_stdout(), pump_stderr())
    timed_out = idle = False
    try:
        while True:
            try:
                await asyncio.wait_for(asyncio.shield(pumps), timeout=1.0)
                break
            except TimeoutError:
                now = time.monotonic()
                if now - started > timeout_s:
                    timed_out = True
                    break
                if idle_timeout_s is not None and now - last_output > idle_timeout_s:
                    idle = True
                    break
    except asyncio.CancelledError:
        await asyncio.to_thread(kill_tree, proc.pid)
        pumps.cancel()
        raise
    if timed_out or idle:
        await asyncio.to_thread(kill_tree, proc.pid)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(pumps, timeout=10)
    returncode = await proc.wait()
    return ProcessResult(
        argv=list(argv),
        returncode=returncode,
        stdout="".join(out_parts),
        stderr="".join(err_parts),
        duration_s=time.monotonic() - started,
        timed_out=timed_out,
        idle_timed_out=idle,
        pid=proc.pid,
        pid_create_time=create_time,
    )
