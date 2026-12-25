"""Mission planning by the Project Manager role.

The agent reads the repository (read-only policy) and returns a ``TaskPlan`` as JSON.
SADS validates the plan (schema, roles, dependencies, gates) and stores it. The mission
then waits for human approval. An invalid plan is retried once with the validation
error as feedback.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from sads.agents.roles import dispatchable_roles, get_role, load_roles
from sads.core.enums import MissionStatus, RunOutcome
from sads.core.errors import SADSError
from sads.db.models import Mission, Project, Run, Task
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.orchestrator.dispatch import AgentServices, build_system_prompt, required_capabilities
from sads.orchestrator.events import record_event
from sads.orchestrator.missions import PlanError, TaskPlan, attach_plan
from sads.projects.registry import project_config
from sads.providers.availability import LABELS
from sads.providers.router import RouteRequest
from sads.providers.runtimes.base import AgentRunRequest, AgentRunResult
from sads.security.audit import ingest_hook_log
from sads.security.policy import RunPolicy
from sads.vcs import git

PLANNER_ROLE = "project-manager"
REPO_MODIFIED = "the planner modified the repository"


def plan_schema() -> dict[str, Any]:
    return TaskPlan.model_json_schema()


def planning_prompt(goal: str, project: Project, feedback: str | None) -> str:
    roles = load_roles()
    catalogue = "\n".join(
        f"- {name}: {roles[name].description} (produces {roles[name].produces})"
        for name in dispatchable_roles()
        if name != PLANNER_ROLE
    )
    config = project_config(project)
    gates = ", ".join(config.gates) or "(none declared)"
    mandatory = ", ".join(config.mandatory_gates()) or "none"
    text = f"""# Mission goal
{goal.strip()}

# Project
Name: {project.name}. Declared quality gates: {gates}. Mandatory gates: {mandatory}.

# Roles you may assign
{catalogue}

# Output
Return only a JSON object matching this schema (no prose, no code fences):
{json.dumps(plan_schema())}

Task keys are short lowercase identifiers. "depends_on" lists keys of tasks that must finish first.
Use "required_gates" only to restrict a task to a subset of the declared gates; omit it otherwise.
"""
    if feedback:
        text += f"\n# Your previous plan was rejected\n{feedback}\nFix these problems.\n"
    return text


def extract_json(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found in the answer")
    value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("the answer is not a JSON object")
    return value


def validate_plan(data: dict[str, Any]) -> TaskPlan:
    plan = TaskPlan.model_validate(data)
    allowed = set(dispatchable_roles())
    unknown = sorted({t.role for t in plan.tasks if t.role not in allowed})
    if unknown:
        raise PlanError(f"unknown roles {unknown}; allowed: {sorted(allowed)}")
    return plan


async def plan_mission(
    services: AgentServices, mission_id: str, *, max_rounds: int = 2
) -> list[Task]:
    feedback: str | None = None
    stop_reason = f"no valid plan after {max_rounds} attempts"
    for _round in range(max_rounds):
        try:
            result, run_id = await _run_planner(services, mission_id, feedback)
        except PlanError:
            raise  # the mission cannot be planned in its state: nothing to record
        except SADSError as exc:  # no provider can run the Project Manager now
            feedback, stop_reason = str(exc)[:4000], "no provider can plan it now"
            break
        try:
            if not result.ok:
                raise PlanError(result.error or "planner failed")
            plan = validate_plan(result.structured or extract_json(result.summary))
            with write_session(services.session_factory) as s:
                mission = s.get_one(Mission, mission_id)
                project = s.get_one(Project, mission.project_id)
                tasks = attach_plan(s, mission, plan, project_config(project))
                s.commit()
                return tasks
        except (ValueError, ValidationError, PlanError) as exc:
            feedback = str(exc)[:4000]
            _record_planning_failure(services, mission_id, run_id, feedback)
            if result.error.startswith(REPO_MODIFIED):
                stop_reason = "planning stopped"  # a policy breach is not retried
                break
            if result.transient:
                why = LABELS[result.pause.reason] if result.pause else "unavailable"
                stop_reason = f"provider unavailable ({why}); try again later"
                break
    with write_session(services.session_factory) as s:
        mission = s.get_one(Mission, mission_id)
        mission.status = MissionStatus.DRAFT
        record_event(
            s,
            "mission.planning_failed",
            {"mission_id": mission_id, "error": feedback},
            project_id=mission.project_id,
        )
        s.commit()
    raise PlanError(f"{stop_reason}: {feedback}")


async def _run_planner(
    services: AgentServices, mission_id: str, feedback: str | None
) -> tuple[AgentRunResult, str]:
    with write_session(services.session_factory) as s:
        mission = s.get_one(Mission, mission_id)
        if mission.status not in (MissionStatus.DRAFT, MissionStatus.PLANNING):
            raise PlanError(f"mission is {mission.status}; only draft missions can be planned")
        project = s.get_one(Project, mission.project_id)
        prompt = planning_prompt(mission.goal, project, feedback)
        project_id, override = project.id, (mission.provider_override or {}).get("provider")

    def start(s: Session) -> None:
        # Checked again in the transaction that starts the run: two requests to plan
        # the same mission cannot both go through.
        current = s.get_one(Mission, mission_id)
        if current.status not in (MissionStatus.DRAFT, MissionStatus.PLANNING):
            raise PlanError(f"mission is {current.status}; only draft missions can be planned")
        current.status = MissionStatus.PLANNING

    return await run_read_only(
        services,
        project_id=project_id,
        prompt=prompt,
        schema=plan_schema(),
        purpose="planning",
        mission_id=mission_id,
        override=override,
        on_start=start,
    )


async def run_read_only(
    services: AgentServices,
    *,
    project_id: str,
    prompt: str,
    schema: dict[str, Any],
    purpose: str,
    mission_id: str | None = None,
    override: str | None = None,
    on_start: Callable[[Session], None] | None = None,
) -> tuple[AgentRunResult, str]:
    """Run the Project Manager role on the project's repository, read-only, and return
    its answer with the run id. Any change to the repository voids the answer."""
    role = get_role(PLANNER_ROLE)
    with write_session(services.session_factory) as s:
        project = s.get_one(Project, project_id)
        repo = Path(project.repo_path)
        dummy = Task(project_id=project.id, role=role.name, title="plan", required_capabilities=[])
        candidate = (
            services.router()
            .route(
                RouteRequest(
                    capabilities=required_capabilities(role, dummy),
                    classification=project.classification,
                    role=role.name,
                    allowed_providers=project.allowed_providers,
                    override=override,
                )
            )
            .best
        )
        if on_start is not None:
            on_start(s)
        run = Run(
            mission_id=mission_id,
            project_id=project.id,
            purpose=purpose,
            role=role.name,
            provider_id=candidate.provider_id,
            model=candidate.model,
            runtime=candidate.runtime,
        )
        s.add(run)
        s.flush()
        run_dir = services.run_dir(run.id)
        policy = RunPolicy(
            run_id=run.id,
            project_id=project.id,
            role=role.name,
            workspace=str(repo),
            write_globs=[],
            tools=["read"],
            audit_log=str(run_dir / "audit.jsonl"),
        )
        policy.save(run_dir / "policy.json")
        transcript = services.settings.transcripts_dir / f"{run.id}.jsonl"
        run.transcript_path = str(transcript)
        request = AgentRunRequest(
            run_id=run.id,
            provider_id=candidate.provider_id,
            model=candidate.model,
            workspace=repo,
            system_prompt=build_system_prompt(role, project_config(project)),
            task_prompt=prompt,
            policy=policy,
            policy_path=run_dir / "policy.json",
            transcript_path=transcript,
            timeout_s=1800,
            max_turns=40,
            json_schema=schema,
        )
        s.commit()
        run_id = run.id

    status_before = git.run_git(repo, "status", "--porcelain").stdout
    runtime = services.registry.runtime(candidate.provider_id, candidate.model)
    try:
        result = await runtime.run(request)
    except Exception as exc:
        result = AgentRunResult(ok=False, summary="", error=f"{type(exc).__name__}: {exc}")
    status_after = git.run_git(repo, "status", "--porcelain").stdout
    if status_after != status_before:
        touched = sorted(set(status_after.splitlines()) ^ set(status_before.splitlines()))
        result = AgentRunResult(
            ok=False,
            summary=result.summary,
            error=f"{REPO_MODIFIED}; answer discarded. Check these paths: {touched[:20]}",
        )

    with write_session(services.session_factory) as s:
        ingest_hook_log(s, run_dir / "audit.jsonl", actor=f"agent:{role.name}")
        run = s.get_one(Run, run_id)
        run.ended_at = utcnow()
        run.outcome = RunOutcome.SUCCEEDED if result.ok else RunOutcome.FAILED
        run.summary = result.summary[:20_000]
        run.error = result.error[:10_000]
        run.tokens_in, run.tokens_out = result.usage.input_tokens, result.usage.output_tokens
        run.cost_estimate = result.cost_usd
        run.session_id = result.session_id
        s.commit()
    return result, run_id


def _record_planning_failure(
    services: AgentServices, mission_id: str, run_id: str, error: str
) -> None:
    with write_session(services.session_factory) as s:
        mission = s.get_one(Mission, mission_id)
        record_event(
            s,
            "mission.plan_rejected",
            {"mission_id": mission_id, "run_id": run_id, "error": error},
            project_id=mission.project_id,
        )
        s.commit()
