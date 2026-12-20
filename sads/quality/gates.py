"""Quality gates. SADS runs them itself, never the agent.

* A gate is an argv list from ``.sads/project.yaml``. It runs in a checkout of the exact
  commit, on the host or in a Docker image (``--network none`` unless the gate needs
  the network).
* Evidence per gate: command, exit code, duration, full log with its SHA-256, and the
  commit. Secret values injected into a gate's environment are masked in its log.
* A missing tool gives ``skipped``, which never counts as passed.
* The built-in ``secret-scan`` gate scans the files changed since a base commit.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from sads.core.enums import GateStatus
from sads.execution.process import build_env, run_process
from sads.projects.config import GateSpec
from sads.providers.config import resolve_secret
from sads.quality.secrets_scan import scan_files
from sads.vcs.git import run_git

SECRET_SCAN_GATE = "secret-scan"  # noqa: S105 (a gate name)
_ENV_ENTRY = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)(?:=(.+))?$")
_MIN_MASKED = 4  # shorter values would mask ordinary text


@dataclass
class GateOutcome:
    gate: str
    status: GateStatus
    command: str
    exit_code: int | None
    duration_s: float
    log_path: Path
    log_sha256: str
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.status is GateStatus.PASSED


@dataclass
class GateEnv:
    env: dict[str, str]
    names: list[str] = field(default_factory=list)
    secrets: list[str] = field(default_factory=list)


def gate_env(spec: GateSpec) -> GateEnv:
    """``NAME`` passes a host variable through; ``NAME=env://X`` or ``NAME=secret://n``
    resolves a reference. Every value passed this way is masked in the log."""
    extra: dict[str, str] = {}
    inherit: list[str] = []
    names: list[str] = []
    secrets: list[str] = []
    for entry in spec.env:
        match = _ENV_ENTRY.match(entry)
        if not match:
            raise ValueError(f"invalid gate env entry '{entry}' (use NAME or NAME=secret://x)")
        name, reference = match.groups()
        names.append(name)
        if reference is None:
            inherit.append(name)
            value = os.environ.get(name, "")
        else:
            value = resolve_secret(reference) or ""
            extra[name] = value
        if len(value) >= _MIN_MASKED:
            secrets.append(value)
    return GateEnv(build_env(extra, inherit=inherit), names, secrets)


def mask(text: str, secrets: list[str]) -> str:
    for value in sorted(secrets, key=len, reverse=True):
        text = text.replace(value, "***")
    return text


def docker_argv(spec: GateSpec, workspace: Path, env_names: list[str]) -> list[str]:
    argv = ["docker", "run", "--rm", "-v", f"{workspace}:/work", "-w", "/work"]
    if not spec.network:
        argv += ["--network", "none"]
    for name in env_names:
        argv += ["-e", name]  # the value comes from docker's own environment
    return [*argv, str(spec.docker_image), *spec.command]


def changed_files(workspace: Path, base: str) -> list[str]:
    out = run_git(workspace, "diff", "--name-only", "--diff-filter=AMR", f"{base}..HEAD").stdout
    return [line for line in out.splitlines() if line]


def tail(path: Path, chars: int = 1500) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-chars:]
    except OSError:
        return ""


class GateRunner:
    def __init__(self, logs_dir: Path) -> None:
        self.logs_dir = logs_dir

    def log_path(self, scope: str, gate: str, commit: str) -> Path:
        stamp = time.strftime("%Y%m%dT%H%M%S")
        path = self.logs_dir / "gates" / scope / f"{gate}-{commit[:12]}-{stamp}.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    async def run(
        self, name: str, spec: GateSpec, workspace: Path, commit: str, *, scope: str
    ) -> GateOutcome:
        started = time.monotonic()
        log = self.log_path(scope, name, commit)
        command = " ".join(spec.command)
        try:
            env = gate_env(spec)
        except Exception as exc:  # an unresolvable secret reference: the gate cannot run
            why = f"environment error: {exc}"
            return self._finish(log, name, GateStatus.FAILED, command, None, started, why, why)
        argv = docker_argv(spec, workspace, env.names) if spec.docker_image else list(spec.command)
        command = " ".join(argv)
        try:
            result = await run_process(
                argv, cwd=workspace, env=env.env, timeout_s=spec.timeout_s, idle_timeout_s=None
            )
        except FileNotFoundError as exc:
            why = f"tool not installed: {exc}"
            return self._finish(log, name, GateStatus.SKIPPED, command, None, started, why, why)
        body = mask(
            f"$ {command}\n# commit {commit}\n--- stdout ---\n{result.stdout}\n"
            f"--- stderr ---\n{result.stderr}\n",
            env.secrets,
        )
        if result.timed_out:
            status, detail = GateStatus.FAILED, f"timed out after {spec.timeout_s}s"
        elif result.returncode == 0:
            status, detail = GateStatus.PASSED, ""
        else:
            status, detail = GateStatus.FAILED, f"exit code {result.returncode}"
        return self._finish(log, name, status, command, result.returncode, started, body, detail)

    async def secret_scan(
        self, workspace: Path, commit: str, base: str, *, scope: str
    ) -> GateOutcome:
        started = time.monotonic()
        files = changed_files(workspace, base)
        findings = await asyncio.to_thread(scan_files, workspace, files)
        lines = [str(f) for f in findings] or [f"no secrets found in {len(files)} changed files"]
        status = GateStatus.FAILED if findings else GateStatus.PASSED
        detail = f"{len(findings)} possible secrets" if findings else ""
        return self._finish(
            self.log_path(scope, SECRET_SCAN_GATE, commit),
            SECRET_SCAN_GATE,
            status,
            f"sads secret scan {base[:12]}..{commit[:12]}",
            None,
            started,
            "\n".join(lines),
            detail,
        )

    async def run_all(
        self,
        gates: dict[str, GateSpec],
        workspace: Path,
        commit: str,
        base: str,
        *,
        scope: str,
    ) -> list[GateOutcome]:
        """The secret scan, then each gate in order. Every gate runs, even after a
        failure, so the report is complete."""
        outcomes = [await self.secret_scan(workspace, commit, base, scope=scope)]
        for name, spec in gates.items():
            outcomes.append(await self.run(name, spec, workspace, commit, scope=scope))
        return outcomes

    @staticmethod
    def _finish(
        log: Path,
        gate: str,
        status: GateStatus,
        command: str,
        exit_code: int | None,
        started: float,
        body: str,
        detail: str,
    ) -> GateOutcome:
        data = (body.rstrip("\n") + "\n").encode("utf-8", errors="replace")
        log.write_bytes(data)
        return GateOutcome(
            gate,
            status,
            command,
            exit_code,
            round(time.monotonic() - started, 3),
            log,
            hashlib.sha256(data).hexdigest(),
            detail,
        )


def failure_report(outcomes: list[GateOutcome]) -> str:
    return "\n\n".join(
        f"gate '{o.gate}' {o.status.value} ({o.detail or o.command}):\n{tail(o.log_path)}"
        for o in outcomes
        if not o.passed
    )
