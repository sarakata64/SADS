"""The ``INTEGRATING`` stage: merge a finished task branch into its mission's
integration branch, then close the task.

A conflict fails the attempt. The next attempt syncs the task branch with the
integration branch, which leaves the conflicts in the task worktree for the agent to
resolve (see ``dispatch``). Merges of one mission run one at a time.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path

from sads.core.enums import TaskState
from sads.db.models import Mission, Project, Task
from sads.db.session import write_session
from sads.orchestrator.dispatch import AgentServices
from sads.orchestrator.events import record_event
from sads.orchestrator.scheduler import Lease, StageOutcome
from sads.vcs.git import GitError
from sads.vcs.integration import IntegrationError

log = logging.getLogger(__name__)


@dataclass
class _Plan:
    task_id: str
    project_id: str
    repo: Path
    project_name: str
    mission_id: str | None
    integration_branch: str | None
    task_branch: str | None
    worktree: str | None
    title: str


class IntegrationStage:
    def __init__(self, services: AgentServices) -> None:
        self.services = services

    async def __call__(self, lease: Lease) -> StageOutcome:
        return await asyncio.to_thread(self._integrate, lease)

    def _load(self, task_id: str) -> _Plan:
        with self.services.session_factory() as s:
            task = s.get_one(Task, task_id)
            project = s.get_one(Project, task.project_id)
            mission = s.get(Mission, task.mission_id) if task.mission_id else None
            return _Plan(
                task.id,
                project.id,
                Path(project.repo_path),
                project.name,
                mission.id if mission else None,
                mission.integration_branch if mission else None,
                task.branch,
                task.worktree_path,
                task.title,
            )

    def _integrate(self, lease: Lease) -> StageOutcome:
        plan = self._load(lease.task_id)
        if plan.task_branch is None:
            return StageOutcome.ok(TaskState.DONE, "nothing to integrate (no branch)")
        if plan.mission_id is None or plan.integration_branch is None:
            # A task outside a mission has no integration branch; its branch is the result.
            return StageOutcome.ok(TaskState.DONE, f"branch {plan.task_branch} is ready")
        try:
            result = self.services.integration.merge_task(
                plan.repo,
                plan.project_name,
                plan.mission_id,
                plan.integration_branch,
                plan.task_branch,
                f"Integrate {plan.task_branch}: {plan.title[:60]}\n\nSADS task {plan.task_id}",
            )
        except (IntegrationError, GitError) as exc:
            return StageOutcome.fail(f"integration failed: {exc}")
        if not result.ok:
            return StageOutcome.fail(
                f"merge conflict with {plan.integration_branch} in {result.conflicts[:20]}; "
                "the next attempt merges the integration branch into the task branch and "
                "asks the agent to resolve the conflicts"
            )
        with write_session(self.services.session_factory) as s:
            record_event(
                s,
                "task.integrated",
                {
                    "task_id": plan.task_id,
                    "branch": plan.task_branch,
                    "into": plan.integration_branch,
                    "commit": result.commit,
                    "already_merged": result.already_merged,
                },
                project_id=plan.project_id,
            )
            s.commit()
        if plan.worktree:
            try:
                self.services.worktrees.remove(plan.repo, Path(plan.worktree))
            except GitError:  # the branch is kept; a locked directory is cleaned up later
                log.warning("could not remove worktree", extra={"path": plan.worktree})
        return StageOutcome.ok(TaskState.DONE, f"integrated at {(result.commit or '')[:12]}")
