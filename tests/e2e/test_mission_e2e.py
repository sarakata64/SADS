"""End to end, black box: a whole mission through SADS's own processes and interfaces.

Everything runs as a user would run it, in separate processes, on a throwaway
``SADS_HOME`` and a throwaway git repository:

* ``sads init``, ``sads project add``, ``sads mission plan-auto``, ``sads run``,
  ``sads mission deliver`` and ``sads audit verify`` through the CLI;
* mission creation, plan approval, verification, approvals and observation through the
  HTTP API of a real ``sads serve`` process;
* the model is a scripted OpenAI-compatible server in its own process
  (``tests/helpers/scripted_llm_server.py``), reached over real HTTP by the built-in
  ``sads_agent`` runtime. Gates, review, git integration and policy are all real.

The scenario: planning by the Project Manager role, plan approval, two tasks running in
parallel, one failing its gate and fixed on retry, independent review by another
model, a dependent task, a hard kill of the scheduler while that task's agent is
mid-run, recovery and resume by a new scheduler, verification of the integration
commit, delivery refused until a human approves, then delivered.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec, save_providers
from sads.providers.types import Capability, DataLocation
from tests.helpers.e2e import Sads, calc_repo, wait_for

REPO_ROOT = Path(__file__).resolve().parents[2]
LLM_SERVER = REPO_ROOT / "tests" / "helpers" / "scripted_llm_server.py"
GOAL = "Add subtraction and multiplication to calc, with tests and documentation."
CAPS = [
    Capability.TOOL_USE,
    Capability.STRUCTURED_OUTPUT,
    Capability.EDIT_FILES,
    Capability.RUN_SHELL,
    Capability.LONG_CONTEXT,
]


@pytest.fixture
def sads(tmp_path: Path) -> Iterator[Sads]:
    driver = Sads(tmp_path)
    try:
        yield driver
    finally:
        driver.close()


def scripted_provider(port: int) -> ProvidersFile:
    return ProvidersFile(
        providers={
            "scripted": ProviderSpec(
                type="openai_compat",
                description="Scripted OpenAI-compatible server (test double)",
                base_url=f"http://127.0.0.1:{port}/v1",
                data_location=DataLocation.LOCAL,
                max_retries=0,
                models={
                    "coder": ModelSpec(capabilities=CAPS, rank=10),
                    "checker": ModelSpec(capabilities=CAPS, rank=20),
                },
            )
        }
    )


def overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return bool(a["started_at"] < b["ended_at"] and b["started_at"] < a["ended_at"])


def test_mission_end_to_end_with_kill_and_recovery(sads: Sads, tmp_path: Path) -> None:
    repo = calc_repo(tmp_path / "calc")
    state = tmp_path / "llm"

    # --- set up, as a user would ------------------------------------------------------
    sads.cli("init")
    llm = sads.start("llm", str(LLM_SERVER), str(state))
    port = int(wait_for("the model server", lambda: _read(state / "port"), 30, llm))
    save_providers(sads.home, scripted_provider(port))
    assert "scripted" in sads.cli("provider", "list").stdout
    sads.cli("project", "add", str(repo))
    api = sads.serve()

    # --- mission: planned by an agent, approved by a human -----------------------------
    mission = sads.post("/projects/calc/missions", {"goal": GOAL})
    mid = mission["id"]
    planned = sads.cli("mission", "plan-auto", mid).stdout
    assert "subtract" in planned and "multiply" in planned and "docs" in planned
    detail = sads.get(f"/missions/{mid}")
    assert detail["status"] == "awaiting_plan_approval"
    tasks = {t["plan_key"]: t for t in detail["tasks"]}
    assert set(tasks) == {"subtract", "multiply", "docs"}
    assert tasks["docs"]["state"] == "pending"  # waits for its two prerequisites
    sads.post(f"/missions/{mid}/approve", {"reason": "plan reviewed"})

    # --- first scheduler: killed while the docs agent is mid-run -----------------------
    run_args = ("-m", "sads.cli", "run", "--max-concurrency", "2", "--retry-base-seconds", "0")
    first = sads.start("scheduler-1", *run_args)
    wait_for("the docs agent to be mid-run", lambda: (state / "held").exists(), 180, first, llm)
    docs = sads.get(f"/tasks/{tasks['docs']['id']}")
    assert docs["state"] == "running"
    owner_pid = int(docs["lease_owner"].split("|")[1])
    killed = first.kill()
    assert owner_pid in killed
    assert not any(psutil.pid_exists(p) for p in killed if p == owner_pid)
    (state / "release").write_text("go", encoding="utf-8")
    still_running = sads.get(f"/tasks/{tasks['docs']['id']}")
    assert still_running["state"] == "running"  # nobody has noticed yet

    # --- second scheduler: recovers the dead worker's task and finishes the mission ----
    second = sads.start("scheduler-2", *run_args)

    def completed() -> bool:
        status = sads.get(f"/missions/{mid}")["status"]
        assert status not in ("failed", "cancelled"), second.output()
        return bool(status == "completed")

    wait_for("the mission to complete", completed, 240, second, llm, api)
    final = {t["plan_key"]: t for t in sads.get(f"/missions/{mid}")["tasks"]}
    assert {k: t["state"] for k, t in final.items()} == dict.fromkeys(final, "done")

    # Parallel work: the two independent tasks' first agent runs overlapped.
    runs = {k: sads.get("/runs", task_id=t["id"]) for k, t in final.items()}
    agent = {
        k: sorted((r for r in v if r["purpose"] == "task"), key=lambda r: r["started_at"])
        for k, v in runs.items()
    }
    assert overlap(agent["subtract"][0], agent["multiply"][0])

    # The gate caught the wrong multiply; the retry was told why and fixed it.
    mul_gates = sorted(
        sads.get("/gates", task_id=final["multiply"]["id"]), key=lambda g: g["created_at"]
    )
    unit = [g["status"] for g in mul_gates if g["gate"] == "unit"]
    assert unit[0] == "failed" and unit[-1] == "passed"
    assert final["multiply"]["attempt"] == 2
    assert [r["outcome"] for r in agent["multiply"]] == ["succeeded", "succeeded"]

    # The killed run was closed as interrupted and the agent resumed its conversation.
    assert [r["outcome"] for r in agent["docs"]] == ["interrupted", "succeeded"]
    requests = [json.loads(line) for line in _read(state / "requests.jsonl").splitlines()]
    docs_turns = [r["turn"] for r in requests if r["kind"] == "docs"]
    assert docs_turns == [0, 1, 1], "the resumed agent must continue, not start over"

    # Independent review by the other model, for every code task.
    for key, task_runs in runs.items():
        reviews = [r for r in task_runs if r["purpose"] == "review"]
        assert reviews and all(r["model"] == "checker" for r in reviews), key
        assert all(r["model"] == "coder" for r in agent[key]), key

    # --- delivery: verified commit, refused until a human approves ---------------------
    verification = sads.post(f"/missions/{mid}/verify")
    assert verification["passed"], verification["report"]
    asked = sads.cli("mission", "deliver", mid)
    assert "approval" in asked.stdout.lower()
    assert _head(repo) != verification["commit"]  # nothing delivered yet
    pending = [a for a in sads.get("/approvals", status="pending") if a["mission_id"] == mid]
    assert len(pending) == 1 and pending[0]["payload"]["commit"] == verification["commit"]
    sads.post(f"/approvals/{pending[0]['id']}/approve", {"reason": "verified and reviewed"})
    delivered = sads.post(f"/missions/{mid}/deliver")
    assert delivered["delivered"] and delivered["commit"] == verification["commit"]

    # The user's checkout now holds the delivered work, and its tests pass.
    assert _head(repo) == verification["commit"]
    for path in ("calc/sub.py", "calc/mul.py", "docs/operations.md"):
        assert (repo / path).is_file(), path
    assert "a * b" in (repo / "calc" / "mul.py").read_text(encoding="utf-8")
    tests = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    assert tests.returncode == 0 and "Ran 3 tests" in tests.stderr, tests.stderr

    # The audit chain is intact, and SADS saw everything it should.
    assert sads.cli("audit", "verify").returncode == 0
    metrics = sads.get("/metrics")
    unit_stats = next(g for g in metrics["gates"] if g["gate"] == "unit")
    assert unit_stats["failed"] >= 1 and unit_stats["passed"] >= 3
    assert {(r["role"], r["model"]) for r in metrics["runs"]} >= {
        ("project-manager", "coder"),
        ("backend-engineer", "coder"),
        ("code-reviewer", "checker"),
    }
    assert sads.get(f"/missions/{mid}")["delivered_commit"] == verification["commit"]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _head(repo: Path) -> str:
    out = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    )
    return out.stdout.strip()
