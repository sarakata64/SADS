"""``sads up`` keeps its services running: its own children and the ones it reuses."""

from __future__ import annotations

import subprocess
from typing import cast

import pytest

from sads import cli_desktop
from sads.cli_desktop import Service, SupervisionError, Supervisor


class FakeProc:
    def __init__(self, argv: list[str]) -> None:
        self.argv = argv
        self.code: int | None = None

    def poll(self) -> int | None:
        return self.code


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(
    alive: dict[str, bool],
) -> tuple[Supervisor, list[FakeProc], list[str], Clock]:
    spawned: list[FakeProc] = []
    said: list[str] = []
    clock = Clock()

    def spawn(argv: list[str]) -> subprocess.Popen[bytes]:
        proc = FakeProc(argv)
        spawned.append(proc)
        return cast("subprocess.Popen[bytes]", proc)

    services = [
        Service("api", ["serve"], lambda: alive["api"], reused="API already running"),
        Service("scheduler", ["run"], lambda: alive["scheduler"], reused="scheduler reused"),
    ]
    return Supervisor(services, spawn, say=said.append, clock=clock), spawned, said, clock


def test_a_child_that_exits_is_started_again() -> None:
    supervisor, spawned, said, _clock = make({"api": False, "scheduler": False})
    supervisor.start_missing()
    assert [p.argv for p in spawned] == [["serve"], ["run"]]

    spawned[1].code = 3
    supervisor.check()
    assert [p.argv for p in spawned] == [["serve"], ["run"], ["run"]]
    assert "scheduler exited with code 3; starting it again" in said
    assert dict(supervisor.children)["scheduler"] is spawned[2]


def test_a_reused_scheduler_that_stops_is_replaced_by_our_own() -> None:
    alive = {"api": False, "scheduler": True}
    supervisor, spawned, said, clock = make(alive)
    supervisor.start_missing()
    assert "scheduler reused" in said
    assert [p.argv for p in spawned] == [["serve"]]

    alive["scheduler"] = False
    supervisor.check()  # not probed yet: a reused service is checked every PROBE_EVERY_S
    assert len(spawned) == 1
    clock.now += cli_desktop.PROBE_EVERY_S
    supervisor.check()
    assert [p.argv for p in spawned] == [["serve"], ["run"]]
    assert "the scheduler this command was reusing stopped; starting one" in said

    # From now on it is ours: an exit is noticed at once, without waiting for a probe.
    alive["scheduler"] = True
    spawned[1].code = 1
    supervisor.check()
    assert [p.argv for p in spawned] == [["serve"], ["run"], ["run"]]


def test_a_reused_service_that_still_answers_is_left_alone() -> None:
    supervisor, spawned, _said, clock = make({"api": True, "scheduler": True})
    supervisor.start_missing()
    for _ in range(5):
        clock.now += cli_desktop.PROBE_EVERY_S
        supervisor.check()
    assert spawned == []
    assert supervisor.children == []


def test_a_service_that_keeps_crashing_stops_the_supervision() -> None:
    supervisor, spawned, _said, clock = make({"api": False, "scheduler": False})
    supervisor.start_missing()
    for _ in range(cli_desktop.RESTART_LIMIT):
        spawned[-1].code = 1
        supervisor.check()
        clock.now += 10
    spawned[-1].code = 1
    with pytest.raises(SupervisionError, match="scheduler stopped 6 times"):
        supervisor.check()


def test_old_restarts_are_forgotten() -> None:
    supervisor, spawned, _said, clock = make({"api": False, "scheduler": False})
    supervisor.start_missing()
    for _ in range(cli_desktop.RESTART_LIMIT * 3):
        spawned[-1].code = 1
        supervisor.check()
        clock.now += cli_desktop.RESTART_WINDOW_S / cli_desktop.RESTART_LIMIT + 1
    assert len(spawned) == 2 + cli_desktop.RESTART_LIMIT * 3
