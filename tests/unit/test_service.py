"""``sads service``: the commands it would run, checked with a recording runner.

The real scheduled task or systemd unit of the machine running the tests is never
touched."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from sads.core.errors import SADSError
from sads.core.settings import Settings
from sads.ops import service


class Recorder:
    def __init__(self, returncodes: dict[str, int] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.returncodes = returncodes or {}

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        code = next((c for key, c in self.returncodes.items() if key in argv), 0)
        return subprocess.CompletedProcess(list(argv), code, stdout="enabled\n", stderr="boom")


def test_windows_install_creates_a_logon_task_without_elevation(settings: Settings) -> None:
    run = Recorder()
    message = service.install(settings, platform="win32", run=run)
    [call] = run.calls
    assert call[:5] == ["schtasks", "/Create", "/TN", "SADS", "/SC"]
    assert call[call.index("/SC") + 1] == "ONLOGON"
    assert call[call.index("/RL") + 1] == "LIMITED"
    command = call[call.index("/TR") + 1]
    assert "-m sads.cli up --no-browser --log-file" in command
    assert str(settings.logs_dir / "up.log") in command
    assert "logon" in message


def test_windows_install_refuses_a_command_too_long(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    long_home = settings.model_copy(update={"home": Path("C:/" + "x" * 250)})
    with pytest.raises(SADSError, match="more than the 261"):
        service.install(long_home, platform="win32", run=Recorder())


def test_windows_failures_are_reported(settings: Settings) -> None:
    with pytest.raises(SADSError, match="creating the scheduled task failed"):
        service.install(settings, platform="win32", run=Recorder({"/Create": 1}))


def test_windows_status_and_uninstall(settings: Settings) -> None:
    absent = Recorder({"/Query": 1})
    assert not service.status(settings, platform="win32", run=absent).installed
    assert (
        service.uninstall(settings, platform="win32", run=absent) == "no scheduled task to remove"
    )
    present = Recorder()
    assert service.status(settings, platform="win32", run=present).installed
    service.uninstall(settings, platform="win32", run=present)
    assert ["schtasks", "/Delete", "/TN", "SADS", "/F"] in present.calls


def test_linux_user_unit(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "user"))
    run = Recorder()
    service.install(settings, platform="linux", run=run)
    unit = tmp_path / "user" / ".config" / "systemd" / "user" / "sads.service"
    text = unit.read_text(encoding="utf-8")
    assert f"Environment=SADS_HOME={settings.home}" in text
    assert "-m sads.cli up --no-browser --log-file" in text
    assert "WantedBy=default.target" in text
    assert run.calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "sads.service"],
    ]
    assert "enabled" in service.status(settings, platform="linux", run=run).detail
    service.uninstall(settings, platform="linux", run=run)
    assert not unit.exists()
    assert ["systemctl", "--user", "disable", "--now", "sads.service"] in run.calls


def test_other_platforms_are_refused(settings: Settings) -> None:
    with pytest.raises(SADSError, match="not supported on darwin"):
        service.install(settings, platform="darwin", run=Recorder())
    assert not service.status(settings, platform="darwin", run=Recorder()).installed
