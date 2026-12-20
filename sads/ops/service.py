"""Start SADS when the user logs on: ``sads service install|uninstall|status``.

* **Windows**: a scheduled task ``SADS`` for the current user, triggered at logon, that
  runs ``sads up --no-browser`` without a console window (``pythonw``), writing its
  output to ``SADS_HOME/logs/up.log``. It runs with the user's normal rights
  (``/RL LIMITED``), never elevated.
* **Linux**: a systemd *user* unit ``sads.service`` (``~/.config/systemd/user``),
  enabled and started with ``systemctl --user``.

Nothing here needs administrator rights, and nothing touches other users or the system
configuration. ``sads down`` stops the running services; ``uninstall`` removes the
automatic start.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from sads.core.errors import SADSError
from sads.core.settings import Settings

TASK_NAME = "SADS"
UNIT_NAME = "sads.service"
SCHTASKS_MAX_COMMAND = 261  # schtasks /TR limit

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]


def run_command(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(argv), capture_output=True, text=True, check=False, timeout=60)


@dataclass(frozen=True)
class ServiceStatus:
    installed: bool
    detail: str


def _python(windowless: bool) -> Path:
    exe = Path(sys.executable)
    if windowless:
        candidate = exe.with_name("pythonw.exe")
        if candidate.is_file():
            return candidate
    return exe


def up_command_line(settings: Settings, *, windows: bool) -> list[str]:
    return [
        str(_python(windowless=windows)),
        "-m",
        "sads.cli",
        "up",
        "--no-browser",
        "--log-file",
        str(settings.logs_dir / "up.log"),
    ]


def _quote(arg: str) -> str:
    return f'"{arg}"' if any(c in arg for c in ' \t"') else arg


def systemd_unit(settings: Settings) -> str:
    argv = " ".join(_quote(a) for a in up_command_line(settings, windows=False))
    return (
        "[Unit]\n"
        "Description=SADS (API, dashboard and scheduler)\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        f"Environment=SADS_HOME={settings.home}\n"
        f"ExecStart={argv}\n"
        # Stopping the unit signals every process of its cgroup: API and scheduler too.
        "Restart=on-failure\n"
        "RestartSec=10\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / UNIT_NAME


def _check(result: subprocess.CompletedProcess[str], what: str) -> None:
    if result.returncode != 0:
        raise SADSError(
            f"{what} failed ({result.returncode}): {(result.stderr or result.stdout).strip()}"
        )


def install(settings: Settings, *, platform: str = sys.platform, run: Runner = run_command) -> str:
    settings.ensure_dirs()
    if platform == "win32":
        command = subprocess.list2cmdline(up_command_line(settings, windows=True))
        if len(command) > SCHTASKS_MAX_COMMAND:
            raise SADSError(
                f"the start command is {len(command)} characters, more than the "
                f"{SCHTASKS_MAX_COMMAND} a scheduled task accepts; use a shorter SADS_HOME"
            )
        _check(
            run(
                [
                    "schtasks",
                    "/Create",
                    "/TN",
                    TASK_NAME,
                    "/SC",
                    "ONLOGON",
                    "/TR",
                    command,
                    "/RL",
                    "LIMITED",
                    "/F",
                ]
            ),
            "creating the scheduled task",
        )
        return f"scheduled task '{TASK_NAME}' runs 'sads up' at each logon"
    if platform.startswith("linux"):
        path = unit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(systemd_unit(settings), encoding="utf-8")
        _check(run(["systemctl", "--user", "daemon-reload"]), "systemctl daemon-reload")
        _check(run(["systemctl", "--user", "enable", UNIT_NAME]), "enabling the unit")
        return f"user unit {path} is enabled; start it now with: systemctl --user start sads"
    raise SADSError(f"automatic start is not supported on {platform}")


def uninstall(
    settings: Settings, *, platform: str = sys.platform, run: Runner = run_command
) -> str:
    if platform == "win32":
        if not status(settings, platform=platform, run=run).installed:
            return "no scheduled task to remove"
        _check(run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]), "deleting the task")
        return (
            f"scheduled task '{TASK_NAME}' removed (running services: stop them with 'sads down')"
        )
    if platform.startswith("linux"):
        path = unit_path()
        if not path.exists():
            return "no user unit to remove"
        run(["systemctl", "--user", "disable", "--now", UNIT_NAME])
        path.unlink()
        _check(run(["systemctl", "--user", "daemon-reload"]), "systemctl daemon-reload")
        return f"user unit {path} disabled and removed"
    raise SADSError(f"automatic start is not supported on {platform}")


def status(
    settings: Settings, *, platform: str = sys.platform, run: Runner = run_command
) -> ServiceStatus:
    if platform == "win32":
        result = run(["schtasks", "/Query", "/TN", TASK_NAME])
        if result.returncode != 0:
            return ServiceStatus(False, "not installed")
        return ServiceStatus(True, f"scheduled task '{TASK_NAME}' (at logon)")
    if platform.startswith("linux"):
        if not unit_path().exists():
            return ServiceStatus(False, "not installed")
        result = run(["systemctl", "--user", "is-enabled", UNIT_NAME])
        return ServiceStatus(True, f"user unit {UNIT_NAME}: {result.stdout.strip() or 'unknown'}")
    return ServiceStatus(False, f"not supported on {platform}")
