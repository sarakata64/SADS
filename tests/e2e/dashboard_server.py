"""Serve the real API and the built dashboard on a throwaway SADS_HOME, for Playwright.

Usage: python tests/e2e/dashboard_server.py <port>
SADS_HOME and the fixture repository go in a new temporary directory; nothing else on
the machine is touched.
The API token comes from SADS_API_TOKEN. Everything is created through SADS's own
services and state machine, on a real git repository. Only execution records (runs,
gate results) are written directly, as the scheduler would after real runs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

GIT = ["git", "-c", "user.name=SADS E2E", "-c", "user.email=e2e@example.invalid"]


def git(repo: Path, *args: str) -> str:
    out = subprocess.run([*GIT, *args], cwd=repo, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def make_repo(path: Path, knowledge: dict[str, str] | None = None) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    (path / "README.md").write_text("# shop\n", encoding="utf-8")
    (path / "app.py").write_text("PRICE = 10\n", encoding="utf-8")
    for name, body in (knowledge or {}).items():
        target = path / ".sads" / "knowledge" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "initial")
    return path


def seed(home: Path) -> None:
    from sads import services
    from sads.core.enums import (
        ApprovalKind,
        AuditDecision,
        GateStatus,
        RunOutcome,
        TaskState,
    )
    from sads.core.settings import Settings
    from sads.db.migrate import upgrade
    from sads.db.models import Approval, GateResult, Run, Task
    from sads.db.session import create_db_engine, create_session_factory, write_session
    from sads.knowledge.store import capture_lesson, index_global
    from sads.orchestrator.state_machine import transition
    from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec, save_providers
    from sads.providers.types import Capability
    from sads.security.audit import append_audit

    settings = Settings()
    settings.ensure_dirs()
    upgrade(settings.effective_database_url)
    repo = make_repo(
        home.parent / "repos" / "shop",
        {"pricing.md": "# Pricing rules\n\nPrices include VAT and are rounded to the cent.\n"},
    )
    other_repo = make_repo(
        home.parent / "repos" / "warehouse",
        {"stock.md": "# Warehouse stock plan\n\nPrices for suppliers are confidential.\n"},
    )
    branch = "sads/integration/e2e"
    git(repo, "switch", "-q", "-c", branch)
    (repo / "app.py").write_text("PRICE = 12\n", encoding="utf-8")
    git(repo, "commit", "-qam", "raise the price")
    commit = git(repo, "rev-parse", "HEAD")
    git(repo, "switch", "-q", "main")

    engine = create_db_engine(settings.effective_database_url)
    sf = create_session_factory(engine)
    with write_session(sf) as s:
        project = services.add_project(
            s,
            settings,
            str(repo),
            config={"name": "shop", "gates": {"unit": {"command": ["pytest"]}}},
            write_config=False,
        )
        services.add_project(
            s,
            settings,
            str(other_repo),
            config={"name": "warehouse", "gates": {"unit": {"command": ["pytest"]}}},
            write_config=False,
        )
        index_global(s)
        mission = services.create_mission(s, project.id, "Raise prices by 20 percent")
        plan = {
            "tasks": [
                {"key": "api", "role": "backend-engineer", "title": "Update the price API"},
                {
                    "key": "ui",
                    "role": "frontend-engineer",
                    "title": "Show the new prices",
                    "depends_on": ["api"],
                },
                {
                    "key": "audit",
                    "role": "security-auditor",
                    "title": "Audit the pricing change",
                    "kind": "analysis",
                },
            ]
        }
        tasks = {t.plan_key: t for t in services.attach_plan(s, mission.id, plan)}
        services.approve_plan(s, settings, mission.id)
        s.flush()
        api_task, audit_task = tasks["api"], tasks["audit"]
        for state in (TaskState.READY, TaskState.RUNNING, TaskState.FAILED, TaskState.NEEDS_HUMAN):
            transition(s, api_task, state, actor="sads:scheduler", reason="e2e")
        api_task.last_error = "quality gates did not pass: gate 'unit' failed (exit code 1)"
        api_task.handoff = "Rounded prices with Decimal."
        capture_lesson(s, api_task, "gate 'unit' failed: 0.1 + 0.2 != 0.3")
        transition(s, audit_task, TaskState.READY, actor="sads:scheduler")
        transition(s, audit_task, TaskState.RUNNING, actor="sads:scheduler")

        transcript = settings.transcripts_dir / "e2e-run.jsonl"
        transcript.write_text(
            "\n".join(
                json.dumps(e)
                for e in [
                    {"type": "user", "text": "Update the price API"},
                    {"type": "tool_call", "name": "write_file", "text": "app.py"},
                    {"type": "finish", "summary": "Raised PRICE to 12."},
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        run = Run(
            task_id=api_task.id,
            mission_id=mission.id,
            project_id=project.id,
            role="backend-engineer",
            provider_id="local-llm",
            model="coder",
            runtime="sads_agent",
            outcome=RunOutcome.FAILED,
            summary="Raised PRICE to 12.",
            denials=["run_command: pushing is reserved to SADS after approval"],
            tokens_in=1200,
            tokens_out=300,
            cost_estimate=0.0123,
            transcript_path=str(transcript),
        )
        s.add(run)
        log = settings.logs_dir / "gates" / api_task.id / "unit.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("$ pytest\nFAILED test_price.py::test_vat\n1 failed\n", encoding="utf-8")
        s.add(
            GateResult(
                task_id=api_task.id,
                gate="unit",
                command="pytest",
                status=GateStatus.FAILED,
                exit_code=1,
                duration_s=1.5,
                log_path=str(log),
                log_sha256="a" * 64,
                commit_sha=commit,
            )
        )
        append_audit(
            s,
            actor="agent:backend-engineer",
            action="tool:write_file",
            decision=AuditDecision.ALLOW,
            target="app.py",
            project_id=project.id,
        )
        append_audit(
            s,
            actor="agent:backend-engineer",
            action="tool:run_command",
            decision=AuditDecision.DENY,
            target="git push",
            reason="pushing is reserved to SADS after approval",
            project_id=project.id,
        )
        s.add(
            Approval(
                project_id=project.id,
                task_id=api_task.id,
                mission_id=mission.id,
                kind=ApprovalKind.DESTRUCTIVE_COMMAND,
                requested_by="agent:backend-engineer",
                payload={
                    "command": "git reset --hard HEAD~1",
                    "reason": "hard reset is destructive",
                },
            )
        )
        s.add(
            Approval(
                project_id=project.id,
                mission_id=mission.id,
                kind=ApprovalKind.MERGE_PROTECTED,
                requested_by="user:owner",
                payload={"commit": commit, "target": "main", "integration_branch": branch},
            )
        )
        s.commit()
        assert s.get_one(Task, api_task.id).state is TaskState.NEEDS_HUMAN
    engine.dispose()
    save_providers(
        settings.home,
        ProvidersFile(
            providers={
                "local-llm": ProviderSpec(
                    type="openai_compat",
                    base_url="http://127.0.0.1:9/v1",
                    description="Local model server (E2E fixture)",
                    models={"coder": ModelSpec(capabilities=[Capability.TOOL_USE], rank=5)},
                )
            }
        ),
    )


def main() -> None:
    port = int(sys.argv[1])
    home = Path(tempfile.mkdtemp(prefix="sads-e2e-")) / "home"
    os.environ["SADS_HOME"] = str(home)
    seed(home)

    import uvicorn

    from sads.api.app import create_app
    from sads.core.settings import Settings

    settings = Settings()
    if not (settings.effective_dashboard_dir / "index.html").is_file():
        raise SystemExit("build the dashboard first: npm run build (in dashboard/)")
    uvicorn.run(
        create_app(settings, extra_routers=[_test_router(settings)]),
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )


def _test_router(settings: object) -> object:
    """Test-only route (behind the bearer token): a fresh one-time sign-in code, as
    'sads open' would make, so the browser test can follow a sign-in link."""
    from fastapi import APIRouter

    from sads.core.settings import Settings
    from sads.security.login_codes import create_login_code

    assert isinstance(settings, Settings)
    router = APIRouter()

    @router.post("/e2e/login-code")
    def login_code() -> dict[str, str]:
        return {"code": create_login_code(settings)}

    return router


if __name__ == "__main__":
    main()
