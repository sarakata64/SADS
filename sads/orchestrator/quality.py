"""Pipeline stages after the agent: ``GATING`` and ``REVIEW``, plus mission verification.

GATING
    SADS runs the built-in secret scan and the task's required gates on the task's
    exact head commit, records the evidence, and moves on only if every gate passed.
REVIEW
    An independent agent (role ``code-reviewer``) reads the change and answers with a
    JSON verdict. SADS prefers a different model from the one that wrote the code. The
    reviewer works read-only: if it modifies tracked files, its review is discarded.
    ``request_changes`` or any blocking finding fails the attempt; the findings become
    the feedback for the next one.
Mission verification
    Before delivery, the gates run again on the integration commit (the merge of every
    task), in a detached checkout. Delivery requires that evidence.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.agents.roles import get_role
from sads.core.enums import RunOutcome, TaskKind, TaskState
from sads.core.settings import Settings
from sads.db.models import GateResult, Mission, Project, Run, Task
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.orchestrator.delivery import DeliveryError, mission_gates
from sads.orchestrator.dispatch import (
    PAUSE_ON_TRANSIENT_S,
    AgentServices,
    build_system_prompt,
    required_capabilities,
)
from sads.orchestrator.events import record_event
from sads.orchestrator.planner import extract_json
from sads.orchestrator.scheduler import Lease, StageOutcome
from sads.projects.config import GateSpec
from sads.projects.registry import project_config
from sads.providers.router import Candidate, NoProviderError, RouteRequest
from sads.providers.runtimes.base import AgentRunRequest, AgentRunResult
from sads.quality.gates import GateOutcome, GateRunner, failure_report
from sads.security.audit import ingest_hook_log
from sads.security.policy import RunPolicy
from sads.vcs.git import run_git
from sads.vcs.integration import IntegrationManager, rev

REVIEWER_ROLE = "code-reviewer"


# --- GATING -------------------------------------------------------------------------


@dataclass
class GatePlan:
    task_id: str
    project_id: str
    workspace: Path
    commit: str
    base: str
    gates: dict[str, GateSpec]


def record_gate_results(
    session: Session,
    outcomes: list[GateOutcome],
    commit: str,
    *,
    task_id: str | None = None,
    mission_id: str | None = None,
) -> None:
    for o in outcomes:
        session.add(
            GateResult(
                task_id=task_id,
                mission_id=mission_id,
                gate=o.gate,
                command=o.command,
                status=o.status,
                exit_code=o.exit_code,
                duration_s=o.duration_s,
                log_path=str(o.log_path),
                log_sha256=o.log_sha256,
                commit_sha=commit,
            )
        )


class GatingStage:
    """Scheduler handler for ``GATING``."""

    def __init__(self, services: AgentServices) -> None:
        self.services = services
        self.runner = GateRunner(services.settings.logs_dir)

    async def __call__(self, lease: Lease) -> StageOutcome:
        plan = await asyncio.to_thread(self._load, lease.task_id)
        if isinstance(plan, StageOutcome):
            return plan
        try:
            outcomes = await self.runner.run_all(
                plan.gates, plan.workspace, plan.commit, plan.base, scope=plan.task_id
            )
        finally:
            # Gates may write (caches, formatters, build output). Put the worktree back
            # to the gated commit so their by-products never reach the review or the
            # next attempt's commit. Ignored files (the project's own caches) stay.
            await asyncio.to_thread(_restore, plan.workspace, plan.commit)
        await asyncio.to_thread(self._record, plan, outcomes)
        if all(o.passed for o in outcomes):
            return StageOutcome.ok(
                TaskState.REVIEW, f"{len(outcomes)} gates passed at {plan.commit[:12]}"
            )
        return StageOutcome.fail(
            f"quality gates did not pass at {plan.commit[:12]}:\n{failure_report(outcomes)}"
        )

    def _load(self, task_id: str) -> GatePlan | StageOutcome:
        with self.services.session_factory() as s:
            task = s.get_one(Task, task_id)
            if task.kind is TaskKind.ANALYSIS:
                return StageOutcome.ok(TaskState.REVIEW, "analysis task: no gates")
            project = s.get_one(Project, task.project_id)
            mission = s.get(Mission, task.mission_id) if task.mission_id else None
            config = project_config(project)
            base_ref = (mission.integration_branch if mission else None) or project.default_branch
            required = list(task.required_gates)
            worktree, head_commit = task.worktree_path, task.head_commit
        missing = [g for g in required if g not in config.gates]
        if missing:
            return StageOutcome.fail(f"required gates are not declared in the project: {missing}")
        if not worktree or not Path(worktree).is_dir() or not head_commit:
            return StageOutcome.fail("the task has no worktree or head commit to verify")
        workspace = Path(worktree)
        head = rev(workspace, "HEAD")
        if head != head_commit:
            return StageOutcome.fail(
                f"worktree HEAD {head[:12]} differs from the recorded head {head_commit[:12]}"
            )
        if run_git(workspace, "status", "--porcelain", "--untracked-files=no").stdout.strip():
            return StageOutcome.fail("the worktree has uncommitted changes; gates need a commit")
        base = run_git(workspace, "merge-base", base_ref, "HEAD").stdout.strip()
        gates = {name: config.gates[name] for name in required}
        return GatePlan(task_id, project.id, workspace, head, base, gates)

    def _record(self, plan: GatePlan, outcomes: list[GateOutcome]) -> None:
        with write_session(self.services.session_factory) as s:
            record_gate_results(s, outcomes, plan.commit, task_id=plan.task_id)
            record_event(
                s,
                "task.gated",
                {
                    "task_id": plan.task_id,
                    "commit": plan.commit,
                    "results": {o.gate: o.status.value for o in outcomes},
                },
                project_id=plan.project_id,
            )
            s.commit()


def _restore(workspace: Path, commit: str) -> None:
    run_git(workspace, "reset", "-q", "--hard", commit)
    run_git(workspace, "clean", "-q", "-fd")


# --- REVIEW -------------------------------------------------------------------------


class Finding(BaseModel):
    severity: Literal["blocking", "advisory"]
    file: str = ""
    line: int | None = None
    message: str = Field(min_length=1)


class Review(BaseModel):
    verdict: Literal["approve", "request_changes"]
    summary: str
    findings: list[Finding] = Field(default_factory=list)

    @property
    def approved(self) -> bool:
        return self.verdict == "approve" and not any(
            f.severity == "blocking" for f in self.findings
        )


def review_schema() -> dict[str, Any]:
    return Review.model_json_schema()


def review_prompt(task: Task, base: str, head: str, gate_lines: list[str]) -> str:
    return f"""# Review a change

Task: {task.title}

{task.spec.strip() or "(no further specification)"}

The change to review is `git diff {base}..{head}` in the current directory (the
workspace is checked out at {head}). Read it, and the code around it as needed.
SADS already ran these gates on this exact commit:
{chr(10).join(gate_lines) or "(none)"}

Do not modify any file. Answer only with a JSON object:
{{"verdict": "approve" | "request_changes", "summary": "...",
  "findings": [{{"severity": "blocking" | "advisory", "file": "...", "line": 1,
                "message": "..."}}]}}
Use "blocking" only for defects that must be fixed before merge.
"""


def format_findings(review: Review) -> str:
    lines = [f"Independent review: {review.verdict}. {review.summary}".strip()]
    for f in review.findings:
        where = f"{f.file}:{f.line}" if f.file and f.line else f.file or "general"
        lines.append(f"- [{f.severity}] {where}: {f.message}")
    return "\n".join(lines)


@dataclass
class ReviewPlan:
    run_id: str
    task_id: str
    project_id: str
    workspace: Path
    head: str
    candidate: Candidate
    independent: bool
    request: AgentRunRequest


def pick_reviewer(candidates: list[Candidate], author_refs: set[str]) -> tuple[Candidate, bool]:
    """Prefer a model that did not write the code; fall back to the best one."""
    for candidate in candidates:
        if candidate.ref not in author_refs:
            return candidate, True
    return candidates[0], False


class ReviewStage:
    """Scheduler handler for ``REVIEW``."""

    def __init__(self, services: AgentServices) -> None:
        self.services = services

    async def __call__(self, lease: Lease) -> StageOutcome:
        plan = await asyncio.to_thread(self._prepare, lease.task_id)
        if isinstance(plan, StageOutcome):
            return plan
        runtime = self.services.registry.runtime(plan.candidate.provider_id, plan.candidate.model)
        try:
            result = await runtime.run(plan.request)
        except asyncio.CancelledError:
            await asyncio.to_thread(self._close, plan, None, "cancelled", RunOutcome.CANCELLED)
            raise
        except Exception as exc:
            result = AgentRunResult(ok=False, summary="", error=f"{type(exc).__name__}: {exc}")
        return await asyncio.to_thread(self._finish, plan, result)

    def _prepare(self, task_id: str) -> ReviewPlan | StageOutcome:
        services = self.services
        role = get_role(REVIEWER_ROLE)
        with services.session_factory() as s:
            task = s.get_one(Task, task_id)
            if task.kind is TaskKind.ANALYSIS:
                return StageOutcome.ok(TaskState.INTEGRATING, "analysis task: no code review")
            project = s.get_one(Project, task.project_id)
            mission = s.get(Mission, task.mission_id) if task.mission_id else None
            config = project_config(project)
            authors = {
                f"{r.provider_id}/{r.model}"
                for r in s.scalars(select(Run).where(Run.task_id == task.id, Run.purpose == "task"))
            }
            gate_lines = [
                f"- {g.gate}: {g.status.value}"
                for g in s.scalars(
                    select(GateResult).where(
                        GateResult.task_id == task.id, GateResult.commit_sha == task.head_commit
                    )
                )
            ]
            try:
                decision = services.router().route(
                    RouteRequest(
                        capabilities=required_capabilities(role, task),
                        classification=project.classification,
                        role=role.name,
                        allowed_providers=project.allowed_providers,
                        override=(task.provider_override or {}).get("reviewer"),
                    )
                )
            except NoProviderError as exc:
                return StageOutcome.fail(f"no reviewer available: {exc}")
            candidate, independent = pick_reviewer(decision.candidates, authors)
            base_ref = (mission.integration_branch if mission else None) or project.default_branch
            worktree, head = task.worktree_path, task.head_commit
            title, spec = task.title, task.spec
        if not worktree or not Path(worktree).is_dir() or not head:
            return StageOutcome.fail("the task has no worktree or head commit to review")
        workspace = Path(worktree)
        if rev(workspace, "HEAD") != head:
            return StageOutcome.fail("the worktree moved after gating; gates must run again")
        base = run_git(workspace, "merge-base", base_ref, "HEAD").stdout.strip()

        with write_session(services.session_factory) as s:
            run = Run(
                task_id=task_id,
                mission_id=mission.id if mission else None,
                project_id=project.id,
                purpose="review",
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
                workspace=str(workspace),
                write_globs=[],  # read-only
                tools=list(role.tools),
                allow_web=False,
                protected_branches=list(project.protected_branches),
                audit_log=str(run_dir / "audit.jsonl"),
            )
            policy.save(run_dir / "policy.json")
            transcript = services.settings.transcripts_dir / f"{run.id}.jsonl"
            run.transcript_path = str(transcript)
            stored = s.get_one(Task, task_id)
            request = AgentRunRequest(
                run_id=run.id,
                provider_id=candidate.provider_id,
                model=candidate.model,
                workspace=workspace,
                system_prompt=build_system_prompt(role, config),
                task_prompt=review_prompt(stored, base, head, gate_lines),
                policy=policy,
                policy_path=run_dir / "policy.json",
                transcript_path=transcript,
                timeout_s=min(stored.timeout_s, 1800),
                max_turns=40,
                budget_usd=config.budget.get("per_task_usd"),
                json_schema=review_schema(),
            )
            record_event(
                s,
                "review.started",
                {
                    "run_id": run.id,
                    "task_id": task_id,
                    "reviewer": candidate.ref,
                    "authors": sorted(authors),
                    "independent_model": independent,
                    "title": title[:100],
                    "has_spec": bool(spec),
                },
                project_id=project.id,
            )
            s.commit()
            return ReviewPlan(
                run.id, task_id, project.id, workspace, head, candidate, independent, request
            )

    def _finish(self, plan: ReviewPlan, result: AgentRunResult) -> StageOutcome:
        # The reviewer is read-only. Tracked changes void the review; untracked files
        # (caches from running tests) are removed. Either way the worktree goes back to
        # the reviewed commit.
        status = run_git(plan.workspace, "status", "--porcelain").stdout.splitlines()
        tracked = [line[3:] for line in status if not line.startswith("??")]
        if status:
            run_git(plan.workspace, "reset", "--hard", plan.head)
            run_git(plan.workspace, "clean", "-fd")
        review: Review | None = None
        error = ""
        if tracked:
            error = f"the reviewer modified tracked files {tracked[:20]}; review discarded"
        elif result.ok:
            try:
                review = Review.model_validate(result.structured or extract_json(result.summary))
            except (ValueError, ValidationError) as exc:
                error = f"the reviewer's answer is not a valid review: {str(exc)[:1000]}"
        else:
            error = result.error or "the reviewer failed"
        outcome = RunOutcome.SUCCEEDED if review is not None else RunOutcome.FAILED
        self._close(plan, result, error, outcome, review)

        if result.transient:
            self.services.breaker.pause(plan.candidate.provider_id, PAUSE_ON_TRANSIENT_S)
            return StageOutcome.transient(
                f"reviewer {plan.candidate.ref} unavailable: {result.error}", PAUSE_ON_TRANSIENT_S
            )
        if review is None:
            return StageOutcome.fail(error)
        if not review.approved:
            return StageOutcome.fail(format_findings(review))
        return StageOutcome.ok(
            TaskState.INTEGRATING,
            f"approved by {plan.candidate.ref}"
            + ("" if plan.independent else " (same model as the author: no other was available)"),
        )

    def _close(
        self,
        plan: ReviewPlan,
        result: AgentRunResult | None,
        error: str,
        outcome: RunOutcome,
        review: Review | None = None,
    ) -> None:
        with write_session(self.services.session_factory) as s:
            if result is not None:
                ingest_hook_log(
                    s, Path(plan.request.policy.audit_log or ""), actor=f"agent:{REVIEWER_ROLE}"
                )
            run = s.get_one(Run, plan.run_id)
            run.ended_at = utcnow()
            run.outcome = outcome
            run.error = error[:10_000]
            if result is not None:
                run.exit_code = result.exit_code
                run.tokens_in = result.usage.input_tokens
                run.tokens_out = result.usage.output_tokens
                run.cost_estimate = result.cost_usd
                run.cost_is_estimate = result.cost_is_estimate
                run.session_id = result.session_id
                run.denials = list(result.denials)
            if review is not None:
                run.summary = review.model_dump_json()[:20_000]
            elif result is not None:
                run.summary = result.summary[:20_000]
            record_event(
                s,
                "task.reviewed",
                {
                    "task_id": plan.task_id,
                    "run_id": plan.run_id,
                    "commit": plan.head,
                    "reviewer": plan.candidate.ref,
                    "independent_model": plan.independent,
                    "verdict": review.verdict if review else None,
                    "approved": review.approved if review else False,
                    "blocking": sum(1 for f in review.findings if f.severity == "blocking")
                    if review
                    else None,
                    "error": error[:500],
                },
                project_id=plan.project_id,
            )
            s.commit()


# --- mission verification -----------------------------------------------------------


@dataclass
class VerificationOutcome:
    mission_id: str
    commit: str
    passed: bool
    results: dict[str, str]
    report: str


async def verify_mission(
    settings: Settings,
    session_factory: sessionmaker[Session],
    integration: IntegrationManager,
    mission_id: str,
) -> VerificationOutcome:
    """Re-run the gates on the mission's current integration commit and record them."""

    def load() -> tuple[Path, str, str, str, str, dict[str, GateSpec]]:
        with session_factory() as s:
            mission = s.get_one(Mission, mission_id)
            if not mission.integration_branch:
                raise DeliveryError("the mission has no integration branch yet")
            project = s.get_one(Project, mission.project_id)
            tasks = list(s.scalars(select(Task).where(Task.mission_id == mission.id)))
            gates = mission_gates(project_config(project), tasks)
            return (
                Path(project.repo_path),
                project.id,
                project.name,
                mission.integration_branch,
                project.default_branch,
                gates,
            )

    repo, project_id, project_name, branch, default_branch, gates = await asyncio.to_thread(load)
    commit = rev(repo, branch)
    base = run_git(repo, "merge-base", default_branch, commit).stdout.strip()
    checkout = await asyncio.to_thread(
        integration.verification_checkout, repo, project_name, mission_id, commit
    )
    runner = GateRunner(settings.logs_dir)
    outcomes = await runner.run_all(gates, checkout, commit, base, scope=f"mission-{mission_id}")

    def record() -> None:
        with write_session(session_factory) as s:
            record_gate_results(s, outcomes, commit, mission_id=mission_id)
            record_event(
                s,
                "mission.verified",
                {
                    "mission_id": mission_id,
                    "commit": commit,
                    "results": {o.gate: o.status.value for o in outcomes},
                },
                project_id=project_id,
            )
            s.commit()

    await asyncio.to_thread(record)
    return VerificationOutcome(
        mission_id,
        commit,
        all(o.passed for o in outcomes),
        {o.gate: o.status.value for o in outcomes},
        failure_report(outcomes),
    )
