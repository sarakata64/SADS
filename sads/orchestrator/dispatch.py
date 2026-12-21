"""Agent dispatch: the ``READY`` stage handler.

For one leased task:
1. Resolve the role and route to a provider/model (capabilities, classification,
   budget, health).
2. Prepare the task's git worktree and a per-run policy file.
3. Run the agent runtime and stream its activity.
4. Ingest the hook audit log into the hash-chained audit table, commit the agent's
   changes, and verify every changed path against the role's write scope.
5. Record the run (usage, cost, transcript, summary) and hand the task to ``GATING``.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from sads.agents.roles import Role, get_role, load_skills
from sads.core.enums import ApprovalKind, ApprovalStatus, RunOutcome, TaskKind, TaskState
from sads.core.errors import NotFoundError, SADSError
from sads.core.logging import get_logger
from sads.core.settings import Settings
from sads.db.models import (
    Approval,
    Mission,
    Project,
    ProviderVerification,
    Run,
    Task,
    TaskDependency,
)
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.knowledge.store import knowledge_for_prompt
from sads.orchestrator.events import EventBus, EventMessage, record_event
from sads.orchestrator.provider_pause import (
    WAITING_PREFIX,
    Pause,
    current_pause,
    next_budget_day,
    note_budget_reached,
    pause_provider,
)
from sads.orchestrator.scheduler import Lease, StageOutcome
from sads.projects.config import ProjectConfig
from sads.projects.registry import project_config
from sads.providers.availability import DEFAULT_WAIT_S, LABELS, PauseReason
from sads.providers.config import load_providers, providers_path
from sads.providers.registry import ProviderRegistry
from sads.providers.router import Candidate, NoProviderError, Router, RouteRequest
from sads.providers.runtimes.base import AgentRunRequest, AgentRunResult, AgentRuntime
from sads.providers.types import Capability
from sads.security.audit import ingest_hook_log
from sads.security.policy import PolicyEngine, RunPolicy
from sads.vcs.git import run_git
from sads.vcs.integration import (
    IntegrationManager,
    files_with_conflict_markers,
    integration_branch_name,
)
from sads.vcs.worktree import Worktree, WorktreeManager

PAUSE_ON_TRANSIENT_S = 300.0
log = get_logger("application")
RESUMABLE_RUNTIMES = ("claude_code", "sads_agent")


class CircuitBreaker:
    """Pauses a provider after a credit, usage, rate-limit, outage or network problem.

    The pause is stored as an event (``sads.orchestrator.provider_pause``), so the API,
    the dashboard, ``sads doctor`` and a restarted scheduler all see it."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.sf = session_factory

    def pause(
        self,
        provider_id: str,
        seconds: float,
        reason: PauseReason = PauseReason.OUTAGE,
        detail: str = "",
    ) -> Pause:
        with write_session(self.sf) as s:
            pause = pause_provider(s, provider_id, reason, seconds, detail)
            s.commit()
            return pause

    def current(self, provider_id: str) -> Pause | None:
        with self.sf() as s:
            return current_pause(s, provider_id)

    def remaining(self, provider_id: str) -> float:
        pause = self.current(provider_id)
        return pause.remaining(utcnow()) if pause else 0.0

    def is_paused(self, provider_id: str) -> bool:
        return self.current(provider_id) is not None

    def why(self, provider_id: str) -> str | None:
        pause = self.current(provider_id)
        return pause.describe() if pause else None


@dataclass
class AgentServices:
    settings: Settings
    session_factory: sessionmaker[Session]
    registry: ProviderRegistry
    worktrees: WorktreeManager
    bus: EventBus | None = None
    integration: IntegrationManager = field(init=False)
    breaker: CircuitBreaker = field(init=False)

    def __post_init__(self) -> None:
        self.integration = IntegrationManager(self.worktrees, self.settings.home / "locks")
        self.breaker = CircuitBreaker(self.session_factory)
        self._providers_stamp = self._stamp()

    def _stamp(self) -> float | None:
        path = providers_path(self.settings.home)
        return path.stat().st_mtime if path.is_file() else None

    def refresh_providers(self) -> None:
        """Pick up a changed ``providers.yaml`` (a budget or a switch changed from the
        dashboard) without restarting. A file that does not validate is ignored and
        logged: the last good configuration stays in use."""
        stamp = self._stamp()
        if stamp is None or stamp == self._providers_stamp:
            return
        self._providers_stamp = stamp
        try:
            self.registry.config = load_providers(self.settings.home)
        except SADSError:
            log.exception("providers.yaml changed but is not valid; keeping the previous one")

    def router(self) -> Router:
        self.refresh_providers()
        return Router(
            self.registry,
            spent_today=self._spent_today,
            is_paused=self.breaker.why,
            is_verified=self._verified,
        )

    def _spent_today(self, provider_id: str) -> float:
        midnight = datetime.combine(utcnow().date(), dtime(0), tzinfo=UTC)
        with self.session_factory() as s:
            total = s.scalar(
                select(func.coalesce(func.sum(Run.cost_estimate), 0.0)).where(
                    Run.provider_id == provider_id, Run.started_at >= midnight
                )
            )
        return float(total or 0.0)

    def _verified(self, provider_id: str, model: str) -> bool:
        with self.session_factory() as s:
            latest = s.scalar(
                select(ProviderVerification)
                .where(
                    ProviderVerification.provider_id == provider_id,
                    ProviderVerification.model == model,
                )
                .order_by(ProviderVerification.created_at.desc())
                .limit(1)
            )
        return bool(latest and latest.ok)

    def run_dir(self, run_id: str) -> Path:
        path = self.settings.home / "runs" / run_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def publish_activity(self, run_id: str, project_id: str | None, event: dict[str, Any]) -> None:
        if self.bus is not None:
            self.bus.publish(
                EventMessage(
                    seq=0,
                    ts=utcnow(),
                    topic="run.activity",
                    project_id=project_id,
                    payload={"run_id": run_id, **event},
                )
            )


def required_capabilities(role: Role, task: Task) -> set[Capability]:
    caps = set(role.required_capabilities) | {Capability(c) for c in task.required_capabilities}
    if role.writes:
        caps.add(Capability.EDIT_FILES)
    if "shell" in role.tools:
        caps.add(Capability.RUN_SHELL)
    if role.web:
        caps.add(Capability.WEB_ACCESS)
    return caps


def build_system_prompt(role: Role, config: ProjectConfig) -> str:
    skills = load_skills()
    parts = [role.prompt]
    for name in role.skills:
        if name in skills:
            parts.append(f"## Skill: {name}\n{skills[name].body}")
    if config.instructions.strip():
        parts.append(f"## Project instructions ({config.name})\n{config.instructions.strip()}")
    if role.writes:
        scope = role.effective_write_scope(config.write_scopes)
        parts.append("## Your write scope\nYou may only modify paths matching: " + ", ".join(scope))
    if config.gates:
        gates = "\n".join(f"- {name}: `{' '.join(g.command)}`" for name, g in config.gates.items())
        parts.append(f"## Quality gates SADS will run after you finish\n{gates}")
    return "\n\n".join(parts)


def build_task_prompt(
    task: Task,
    handoffs: list[tuple[str, str]],
    conflicts: list[str] | None = None,
    knowledge: list[tuple[str, str]] | None = None,
) -> str:
    lines = [f"# Task: {task.title}", "", task.spec.strip() or "(no further specification)"]
    if task.acceptance_criteria:
        lines += ["", "## Acceptance criteria", *[f"- {c}" for c in task.acceptance_criteria]]
    if task.last_error:
        lines += [
            "",
            "## Previous attempt failed",
            task.last_error[:4000],
            "Fix the cause before anything else.",
        ]
    if conflicts:
        lines += [
            "",
            "## Merge conflicts to resolve first",
            "SADS merged the latest integrated work into your branch. These files contain "
            "conflict markers. Resolve each one by keeping both sides' intent, remove every "
            "marker, and make sure the result builds and passes its tests:",
            *[f"- {path}" for path in conflicts],
        ]
    for title, summary in handoffs:
        if summary.strip():
            lines += ["", f"## Output of prerequisite task: {title}", summary.strip()[:4000]]
    if knowledge:
        lines += [
            "",
            "## Relevant knowledge (from this project and SADS's shared knowledge)",
            "Use it where it applies; the task and the code take precedence.",
        ]
        for title, excerpt in knowledge:
            lines += ["", f"### {title}", excerpt.strip()]
    return "\n".join(lines)


def _task_title(task_prompt: str) -> str:
    return task_prompt.splitlines()[0].removeprefix("# Task: ")[:60]


@dataclass
class PreparedRun:
    run_id: str
    task_id: str
    project_id: str
    repo: Path
    role: Role
    candidate: Candidate
    worktree: Worktree
    base_ref: str
    start_head: str
    kind: TaskKind
    policy: RunPolicy
    request: AgentRunRequest
    runtime: AgentRuntime


class AgentStage:
    """Scheduler handler for ``READY`` tasks."""

    def __init__(self, services: AgentServices) -> None:
        self.services = services

    async def __call__(self, lease: Lease) -> StageOutcome:
        prepared = await asyncio.to_thread(self._prepare, lease)
        if isinstance(prepared, StageOutcome):
            return prepared
        loop = asyncio.get_running_loop()
        pending: list[asyncio.Future[None]] = []

        def on_start(pid: int, create_time: float) -> None:
            record = loop.run_in_executor(None, self._record_pid, prepared.run_id, pid, create_time)
            pending.append(record)

        def on_event(event: dict[str, Any]) -> None:
            self.services.publish_activity(prepared.run_id, prepared.project_id, event)

        prepared.request.on_start = on_start
        prepared.request.on_event = on_event
        try:
            result = await prepared.runtime.run(prepared.request)
        except asyncio.CancelledError:
            await asyncio.to_thread(
                self._close_run, prepared.run_id, RunOutcome.CANCELLED, "cancelled"
            )
            raise
        except Exception as exc:  # runtime failure (e.g. CLI missing) is a failed attempt
            result = AgentRunResult(ok=False, summary="", error=f"{type(exc).__name__}: {exc}")
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        return await asyncio.to_thread(self._finish, prepared, result)

    # --- before the run --------------------------------------------------------------

    def _prepare(self, lease: Lease) -> PreparedRun | StageOutcome:
        """Route, then prepare the worktree, then record the run.

        Git work happens outside any database transaction: holding SQLite's write lock
        during a checkout would serialise every dispatch and stall other workers'
        heartbeats.
        """
        services = self.services
        with services.session_factory() as s:
            task = s.get_one(Task, lease.task_id)
            project = s.get_one(Project, task.project_id)
            mission = s.get(Mission, task.mission_id) if task.mission_id else None
            try:
                role = get_role(task.role)
            except NotFoundError as exc:
                return StageOutcome.fail(str(exc))
            if not role.dispatchable:
                return StageOutcome.fail(f"role '{role.name}' cannot be dispatched to an agent")
            config = project_config(project)
            override = (task.provider_override or {}).get("provider") or (
                (mission.provider_override or {}).get("provider") if mission else None
            )
            try:
                decision = services.router().route(
                    RouteRequest(
                        capabilities=required_capabilities(role, task),
                        classification=project.classification,
                        role=role.name,
                        allowed_providers=project.allowed_providers,
                        override=override,
                    )
                )
            except NoProviderError as exc:
                return wait_for_providers(services, exc) or StageOutcome.fail(str(exc))
            candidate = decision.best
            resume_from = _resumable_run(s, task.id, decision.candidates)
            if resume_from is not None:
                candidate = next(
                    c
                    for c in decision.candidates
                    if c.ref == f"{resume_from.provider_id}/{resume_from.model}"
                )
            handoffs = [
                (t.title, t.handoff)
                for t in s.scalars(
                    select(Task)
                    .join(TaskDependency, TaskDependency.depends_on_id == Task.id)
                    .where(TaskDependency.task_id == task.id)
                )
            ]
            knowledge = knowledge_for_prompt(s, task)
            repo = Path(project.repo_path)
            integration_branch = None
            if mission is not None:
                integration_branch = mission.integration_branch or integration_branch_name(
                    mission.id, mission.goal
                )
        runtime = services.registry.runtime(candidate.provider_id, candidate.model)

        # --- git, outside any transaction ---
        base_ref = project.default_branch
        if integration_branch is not None:
            services.integration.ensure_branch(repo, integration_branch, project.default_branch)
            base_ref = integration_branch
        worktree = services.worktrees.ensure(repo, project.name, task.id, task.title, base_ref)
        start_head = services.worktrees.head(worktree.path)
        conflicts = services.integration.sync_task(worktree.path, base_ref)

        with write_session(services.session_factory) as s:
            stored = s.get_one(Task, task.id)
            if integration_branch is not None and stored.mission_id:
                stored_mission = s.get_one(Mission, stored.mission_id)
                if not stored_mission.integration_branch:
                    stored_mission.integration_branch = integration_branch
            stored.branch = worktree.branch
            stored.worktree_path = str(worktree.path)
            if worktree.created or not stored.base_commit:
                stored.base_commit = worktree.base_commit
            run = Run(
                task_id=task.id,
                mission_id=task.mission_id,
                project_id=project.id,
                purpose="task",
                role=role.name,
                provider_id=candidate.provider_id,
                model=candidate.model,
                runtime=candidate.runtime,
                session_id=((resume_from.session_id if resume_from else None) or str(uuid.uuid4()))
                if candidate.runtime == "claude_code"
                else None,
            )
            s.add(run)
            s.flush()
            run_dir = services.run_dir(run.id)
            policy = RunPolicy(
                run_id=run.id,
                project_id=project.id,
                role=role.name,
                workspace=str(worktree.path),
                write_globs=role.effective_write_scope(config.write_scopes),
                tools=list(role.tools),
                allow_web=role.web,
                protected_branches=list(project.protected_branches),
                audit_log=str(run_dir / "audit.jsonl"),
                approved_commands=approved_commands(s, task.id),
            )
            policy_path = run_dir / "policy.json"
            policy.save(policy_path)
            transcript = services.settings.transcripts_dir / f"{run.id}.jsonl"
            if resume_from is not None and resume_from.transcript_path:
                transcript = Path(resume_from.transcript_path)  # the loop replays it
            run.transcript_path = str(transcript)
            request = AgentRunRequest(
                run_id=run.id,
                provider_id=candidate.provider_id,
                model=candidate.model,
                workspace=worktree.path,
                system_prompt=build_system_prompt(role, config),
                task_prompt=build_task_prompt(task, handoffs, conflicts, knowledge),
                policy=policy,
                policy_path=policy_path,
                transcript_path=transcript,
                timeout_s=task.timeout_s,
                budget_usd=config.budget.get("per_task_usd"),
                session_id=run.session_id,
                resume=resume_from is not None,
            )
            record_event(
                s,
                "run.started",
                {
                    "run_id": run.id,
                    "task_id": task.id,
                    "provider": candidate.ref,
                    "runtime": candidate.runtime,
                    "role": role.name,
                    "reduced_control": candidate.runtime == "external_cli",
                    "resumed_run": resume_from.id if resume_from else None,
                    "conflicts": conflicts,
                },
                project_id=project.id,
            )
            s.commit()
            return PreparedRun(
                run.id,
                task.id,
                project.id,
                repo,
                role,
                candidate,
                worktree,
                base_ref,
                start_head,
                task.kind,
                policy,
                request,
                runtime,
            )

    def _record_pid(self, run_id: str, pid: int, create_time: float) -> None:
        with write_session(self.services.session_factory) as s:
            run = s.get(Run, run_id)
            if run is not None:
                run.pid = pid
                run.pid_create_time = create_time
                run.heartbeat_at = utcnow()
                s.commit()

    def _close_run(self, run_id: str, outcome: RunOutcome, error: str) -> None:
        with write_session(self.services.session_factory) as s:
            run = s.get(Run, run_id)
            if run is not None and run.outcome is RunOutcome.RUNNING:
                run.outcome = outcome
                run.error = error
                run.ended_at = utcnow()
                s.commit()

    # --- after the run ---------------------------------------------------------------

    def _finish(self, prepared: PreparedRun, result: AgentRunResult) -> StageOutcome:
        services = self.services
        wt = prepared.worktree
        head = services.worktrees.commit_all(
            wt.path,
            f"{prepared.role.title}: {_task_title(prepared.request.task_prompt)}\n\n"
            f"SADS task {prepared.task_id}, run {prepared.run_id}, {prepared.candidate.ref}",
        )
        # Only the task's own work counts: changes merged in from the base are excluded.
        base = run_git(wt.path, "merge-base", prepared.base_ref, "HEAD").stdout.strip()
        changed = services.worktrees.changed_files(wt.path, base)
        violations = PolicyEngine(prepared.policy).check_changed_paths(changed)
        markers = [] if violations else files_with_conflict_markers(wt.path, changed)
        quarantined = None
        if violations:
            # Keep the rejected work under a ref for inspection; the task branch goes back
            # to where it was before this run, so a retry starts clean.
            quarantined = services.worktrees.quarantine(
                wt.path, prepared.run_id, prepared.start_head
            )
            head = prepared.start_head
        with write_session(services.session_factory) as s:
            task = s.get_one(Task, prepared.task_id)
            audit = ingest_hook_log(
                s, Path(prepared.policy.audit_log or ""), actor=f"agent:{prepared.role.name}"
            )
            run = s.get_one(Run, prepared.run_id)
            run.ended_at = utcnow()
            run.exit_code = result.exit_code
            run.tokens_in = result.usage.input_tokens
            run.tokens_out = result.usage.output_tokens
            run.cost_estimate = result.cost_usd
            run.cost_is_estimate = result.cost_is_estimate
            run.session_id = result.session_id or run.session_id
            run.summary = result.summary[:20_000]
            run.error = result.error[:10_000]
            run.denials = [*result.denials, *[f"{d.target}: {d.reason}" for d in violations]]
            if result.ok and not violations:
                run.outcome = RunOutcome.SUCCEEDED
            elif result.error.startswith("timed out"):
                run.outcome = RunOutcome.TIMED_OUT
            else:
                run.outcome = RunOutcome.FAILED
            task.head_commit = head
            task.handoff = result.summary[:20_000]
            denied = sum(1 for r in audit if r.get("decision") == "deny")
            requested = request_command_approvals(s, task, run.id, audit)
            record_event(
                s,
                "run.finished",
                {
                    "run_id": run.id,
                    "task_id": task.id,
                    "outcome": run.outcome.value,
                    "changed_files": len(changed),
                    "denied_actions": denied,
                    "cost_usd": result.cost_usd,
                    "head": head,
                    "quarantined_ref": quarantined,
                    "approvals_requested": requested,
                },
                project_id=task.project_id,
            )
            s.commit()

        if result.transient:
            return pause_for(services, prepared.candidate, result)
        if not result.ok:
            return StageOutcome.fail(result.error or "the agent reported a failure")
        if markers:
            return StageOutcome.fail(f"unresolved merge conflict markers in {markers[:20]}")
        if prepared.kind is TaskKind.CODE and not changed:
            # A summary is not evidence: a code task must leave a change to verify.
            return StageOutcome.fail(
                "the agent reported success but the branch has no change; "
                f"its summary was: {result.summary[:500]}"
            )
        if violations:
            listing = "; ".join(f"{d.target}: {d.reason}" for d in violations[:10])
            return StageOutcome.fail(
                f"changes outside the role's write scope were rejected ({listing}); "
                f"the run's work is kept at {quarantined}"
            )
        return StageOutcome.ok(TaskState.GATING, f"{len(changed)} files changed at {head[:12]}")


COMMAND_APPROVAL_KINDS = (ApprovalKind.DESTRUCTIVE_COMMAND, ApprovalKind.SECRET_ACCESS)


def approved_commands(session: Session, task_id: str) -> list[str]:
    """Commands a human approved for this task: they become allowed on later attempts."""
    return [
        str(a.payload.get("command", ""))
        for a in session.scalars(
            select(Approval).where(
                Approval.task_id == task_id,
                Approval.kind.in_(COMMAND_APPROVAL_KINDS),
                Approval.status == ApprovalStatus.APPROVED,
            )
        )
        if a.payload.get("command")
    ]


def request_command_approvals(
    session: Session, task: Task, run_id: str, audit: list[dict[str, object]]
) -> list[str]:
    """Turn refusals a human could authorise into approval requests (one per command).

    Only exact commands are ever approved; pushing, publishing and ref administration
    are never approvable for an agent (the policy does not flag them).
    """
    known = {
        str(a.payload.get("command"))
        for a in session.scalars(
            select(Approval).where(
                Approval.task_id == task.id, Approval.kind.in_(COMMAND_APPROVAL_KINDS)
            )
        )
    }
    created: list[str] = []
    for record in audit:
        if record.get("decision") != "deny" or not record.get("needs_approval"):
            continue
        command = str(record.get("target", ""))
        if record.get("category") != "shell" or not command or command in known:
            continue
        reason = str(record.get("reason", ""))
        approval = Approval(
            project_id=task.project_id,
            task_id=task.id,
            mission_id=task.mission_id,
            kind=ApprovalKind.SECRET_ACCESS
            if "secret" in reason
            else ApprovalKind.DESTRUCTIVE_COMMAND,
            payload={"command": command, "reason": reason, "run_id": run_id, "role": task.role},
            requested_by=f"agent:{task.role}",
        )
        session.add(approval)
        session.flush()
        record_event(
            session,
            "approval.requested",
            {"approval_id": approval.id, "kind": approval.kind.value, "task_id": task.id},
            project_id=task.project_id,
        )
        known.add(command)
        created.append(approval.id)
    return created


def create_agent_services(
    settings: Settings,
    session_factory: sessionmaker[Session],
    *,
    registry: ProviderRegistry | None = None,
    bus: EventBus | None = None,
) -> AgentServices:
    """Wire the dispatch services from ``SADS_HOME/config/providers.yaml``."""
    from sads.providers.config import load_providers

    settings.ensure_dirs()
    return AgentServices(
        settings=settings,
        session_factory=session_factory,
        registry=registry or ProviderRegistry(load_providers(settings.home)),
        worktrees=WorktreeManager(settings.worktrees_dir),
        bus=bus,
    )


def record_probe(
    session: Session, provider_id: str, model: str, ok: bool, checks: dict[str, Any]
) -> None:
    session.add(ProviderVerification(provider_id=provider_id, model=model, ok=ok, checks=checks))
    record_event(session, "provider.verified", {"provider": provider_id, "model": model, "ok": ok})


def _resumable_run(session: Session, task_id: str, candidates: list[Candidate]) -> Run | None:
    """The task's last run, if it was interrupted and its provider is still eligible."""
    last = session.scalars(
        select(Run)
        .where(Run.task_id == task_id, Run.purpose == "task")
        .order_by(Run.started_at.desc())
        .limit(1)
    ).first()
    if last is None or last.outcome is not RunOutcome.INTERRUPTED:
        return None
    if last.runtime not in RESUMABLE_RUNTIMES:
        return None
    if last.runtime == "claude_code" and not last.session_id:
        return None
    if last.runtime == "sads_agent" and not (
        last.transcript_path and Path(last.transcript_path).is_file()
    ):
        return None
    refs = {c.ref for c in candidates}
    return last if f"{last.provider_id}/{last.model}" in refs else None


def pause_for(
    services: AgentServices, candidate: Candidate, result: AgentRunResult
) -> StageOutcome:
    """Pause the provider that reported a problem that is not the task's fault, and make
    the task wait for it without spending one of its attempts."""
    found = result.pause
    reason = found.reason if found else PauseReason.OUTAGE
    wait = found.wait_s if found else DEFAULT_WAIT_S[reason]
    pause = services.breaker.pause(candidate.provider_id, wait, reason, result.error)
    return StageOutcome.transient(
        f"{WAITING_PREFIX} {candidate.provider_id}: {LABELS[reason]}; {result.error}",
        max(pause.remaining(utcnow()), 1.0),
    )


def wait_for_providers(services: AgentServices, exc: NoProviderError) -> StageOutcome | None:
    """When the only providers able to do the work are paused or over their daily budget,
    wait for the earliest one to come back instead of failing the task."""
    waits: list[float] = []
    now = utcnow()
    for ref, why in exc.rejected.items():
        provider_id = ref.split("/")[0]
        if why.startswith("paused"):
            waits.append(services.breaker.remaining(provider_id) or PAUSE_ON_TRANSIENT_S)
        elif why.startswith("daily budget"):
            with write_session(services.session_factory) as s:
                note_budget_reached(s, provider_id, why)
                s.commit()
            waits.append((next_budget_day(now) - now).total_seconds() + 60.0)
    if not waits:
        return None
    return StageOutcome.transient(f"{WAITING_PREFIX}s: {exc}", min(waits))
