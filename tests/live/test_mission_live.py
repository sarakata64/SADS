"""Live: a whole mission run by the real Claude Code CLI, through SADS's processes.

Run with ``uv run pytest -m live tests/live/test_mission_live.py -s``. It uses the
locally logged-in Claude Code: haiku writes and plans, sonnet reviews (so the review is
independent), under a $3 daily budget. Nothing is scripted: the plan, the code and the
review come from the models; SADS runs the real gates, integration and delivery on a
throwaway repository. Typical cost: well under one dollar.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec, save_providers
from sads.providers.types import Capability
from tests.helpers.e2e import Sads, calc_repo, wait_for

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not installed"),
]

GOAL = (
    "Add subtraction and multiplication to the calc package: subtract(a, b) in "
    "calc/sub.py and multiply(a, b) in calc/mul.py, each with a unittest test module in "
    "tests/. Keep the change minimal and follow the style of calc/add.py."
)
CAPS = [
    Capability.TOOL_USE,
    Capability.STRUCTURED_OUTPUT,
    Capability.EDIT_FILES,
    Capability.RUN_SHELL,
    Capability.LONG_CONTEXT,
    Capability.RESUMABLE_SESSION,
]


@pytest.fixture
def sads(tmp_path: Path) -> Iterator[Sads]:
    driver = Sads(tmp_path)
    try:
        yield driver
    finally:
        driver.close()


def claude_provider() -> ProvidersFile:
    return ProvidersFile(
        providers={
            "claude": ProviderSpec(
                type="claude_code",
                description="Claude Code CLI on this machine",
                command="claude",
                daily_budget_usd=3.0,
                models={
                    "haiku": ModelSpec(capabilities=CAPS, rank=10),
                    "sonnet": ModelSpec(capabilities=CAPS, rank=20),
                },
            )
        }
    )


def test_real_mission_with_claude_code(sads: Sads, tmp_path: Path) -> None:
    repo = calc_repo(tmp_path / "calc")
    sads.cli("init")
    save_providers(sads.home, claude_provider())
    sads.cli("project", "add", str(repo))
    api = sads.serve()

    mid = sads.post("/projects/calc/missions", {"goal": GOAL})["id"]
    print(sads.cli("mission", "plan-auto", mid).stdout)
    tasks = sads.get(f"/missions/{mid}")["tasks"]
    assert tasks, "the planner proposed no task"
    sads.post(f"/missions/{mid}/approve", {"reason": "live test"})

    scheduler = sads.start(
        "scheduler", "-m", "sads.cli", "run", "--max-concurrency", "2", "--retry-base-seconds", "5"
    )

    def finished() -> bool:
        detail = sads.get(f"/missions/{mid}")
        stuck = [t for t in detail["tasks"] if t["state"] in ("needs_human", "failed")]
        assert not stuck, [(t["title"], t["state"], t["last_error"][:2000]) for t in stuck]
        return bool(detail["status"] == "completed")

    wait_for("the mission to complete", finished, 1800, scheduler, api)

    runs: list[dict[str, Any]] = sads.get("/runs", mission_id=mid, limit=500)
    for task in sads.get(f"/missions/{mid}")["tasks"]:
        runs += sads.get("/runs", task_id=task["id"])
    seen = {r["id"]: r for r in runs}
    total = sum(r["cost_estimate"] for r in seen.values())
    for r in sorted(seen.values(), key=lambda r: r["started_at"]):
        print(
            f"{r['purpose']:<9} {r['role']:<20} {r['model']:<7} {r['outcome']:<10} "
            f"${r['cost_estimate']:.4f}  {r['summary'][:80]!r}"
        )
    print(f"total ${total:.4f}")
    # Planner and reviewers answer through Claude Code's StructuredOutput tool.
    for r in seen.values():
        assert not [d for d in r["denials"] if "StructuredOutput" in d], r
    planning = [r for r in seen.values() if r["purpose"] == "planning"]
    assert planning and all(r["outcome"] == "succeeded" for r in planning)

    for task in sads.get(f"/missions/{mid}")["tasks"]:
        if task["kind"] != "code":
            continue
        reviews = [
            r
            for r in seen.values()
            if r["task_id"] == task["id"]
            and r["purpose"] == "review"
            and r["outcome"] == "succeeded"
        ]
        assert reviews and reviews[-1]["model"] == "sonnet", task["title"]
        gates = sads.get("/gates", task_id=task["id"])
        assert any(
            g["gate"] == "unit"
            and g["status"] == "passed"
            and g["commit_sha"] == task["head_commit"]
            for g in gates
        ), task["title"]

    verification = sads.post(f"/missions/{mid}/verify")
    assert verification["passed"], verification["report"]
    sads.cli("mission", "deliver", mid)
    pending = [a for a in sads.get("/approvals", status="pending") if a["mission_id"] == mid]
    assert len(pending) == 1
    sads.post(f"/approvals/{pending[0]['id']}/approve", {"reason": "live test"})
    assert sads.post(f"/missions/{mid}/deliver")["delivered"]

    tests = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    print(tests.stderr)
    assert tests.returncode == 0
    check = subprocess.run(
        [
            sys.executable,
            "-c",
            "from calc.sub import subtract; from calc.mul import multiply; "
            "assert subtract(5, 3) == 2 and multiply(4, 3) == 12",
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr
    assert sads.cli("audit", "verify").returncode == 0
