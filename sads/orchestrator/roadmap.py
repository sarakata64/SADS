"""Roadmaps: the missions a specification calls for, proposed by the Project Manager.

A person names a document of the repository (a specification, a brief, a backlog). The
Project Manager reads it, read-only like every planning run, and proposes an ordered
list of missions: a title and a goal that stands on its own. The person reviews and
edits the list. Once approved, the missions go into the project's queue
(``sads.orchestrator.queue``), where they start one after another. Each mission is then
planned and approved as usual: approving a roadmap starts no agent work by itself.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.agents.roles import dispatchable_roles, load_roles
from sads.core.enums import AuditDecision, ProjectStatus, RoadmapStatus
from sads.core.errors import GuardFailedError, NotFoundError, SADSError
from sads.db.models import Project, QueuedMission, Roadmap
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.orchestrator.events import record_event
from sads.orchestrator.planner import PLANNER_ROLE, REPO_MODIFIED, extract_json, run_read_only
from sads.orchestrator.queue import GOAL_MAX, TITLE_MAX, add_goals
from sads.projects.registry import project_config
from sads.providers.availability import LABELS
from sads.security.audit import append_audit

MAX_SPEC_BYTES = 2_000_000
MAX_MISSIONS = 60
STALE_AFTER = timedelta(hours=2)


class RoadmapError(SADSError):
    """The roadmap cannot be proposed, changed or approved."""


class RoadmapMission(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=TITLE_MAX)
    goal: str = Field(min_length=20, max_length=GOAL_MAX)
    phase: str = Field(default="", max_length=100)


class RoadmapProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(default="", max_length=4000)
    missions: list[RoadmapMission] = Field(min_length=1, max_length=MAX_MISSIONS)


def proposal_schema() -> dict[str, Any]:
    return RoadmapProposal.model_json_schema()


def check_spec_path(project: Project, spec: str) -> str:
    """``spec`` as a path inside the repository (forward slashes), or an error."""
    text = spec.strip().replace("\\", "/")
    relative = PurePosixPath(text)
    if not text or relative.is_absolute() or ":" in text or ".." in relative.parts:
        raise RoadmapError("give the document's path inside the repository, such as docs/SPEC.md")
    repo = Path(project.repo_path).resolve()
    target = (repo / relative).resolve()
    if not target.is_relative_to(repo) or ".git" in relative.parts:
        raise RoadmapError("the document must be inside the repository")
    if not target.is_file():
        raise RoadmapError(f"no file '{relative}' in the repository")
    if target.stat().st_size > MAX_SPEC_BYTES:
        raise RoadmapError(f"'{relative}' is larger than {MAX_SPEC_BYTES // 1_000_000} MB")
    return relative.as_posix()


def roadmap_prompt(project: Project, roadmap: Roadmap, feedback: str | None) -> str:
    roles = load_roles()
    catalogue = "\n".join(
        f"- {name}: {roles[name].description}"
        for name in dispatchable_roles()
        if name != PLANNER_ROLE
    )
    config = project_config(project)
    gates = ", ".join(config.gates) or "(none declared)"
    text = f"""# Your task
Read the document `{roadmap.spec_path}` in this repository, and the files it refers to.
Split the work it asks for into an ordered list of missions for SADS. Do not plan the
tasks of each mission: that comes later, one mission at a time.

# How SADS runs missions
- Missions run one after another. Each starts from the result of the previous one, once
  a person has reviewed and delivered it.
- For each mission, the Project Manager later plans about 3 to 15 tasks for these roles:
{catalogue}
- Keep each mission one coherent deliverable that a person can review in one sitting.
- Follow the order, phases and validation steps the document asks for. If it asks for
  design documents first, the first missions produce them.
- Each goal must stand on its own: what to produce and where, the acceptance criteria,
  and the sections of `{roadmap.spec_path}` that apply. Refer to the document by its path.
- Leave out work the repository already contains.
- Write the titles and goals in the language of the document.
- Fill "phase" with the document's name for the phase or stage, when it has one.

# Project
Name: {project.name}. Declared quality gates: {gates}.
"""
    if roadmap.instructions.strip():
        text += f"\n# Instructions from the person\n{roadmap.instructions.strip()}\n"
    text += f"""
# Output
Return only a JSON object matching this schema (no prose, no code fences):
{json.dumps(proposal_schema())}
"""
    if feedback:
        text += f"\n# Your previous answer was rejected\n{feedback}\nFix these problems.\n"
    return text


def get_roadmap(session: Session, roadmap_id: str) -> Roadmap:
    roadmap = session.get(Roadmap, roadmap_id)
    if roadmap is None:
        raise NotFoundError(f"no roadmap '{roadmap_id}'")
    return roadmap


def request_roadmap(
    session: Session, project: Project, spec: str, *, actor: str, instructions: str = ""
) -> Roadmap:
    """Record the request; ``propose_roadmap`` then runs the Project Manager."""
    if project.status is not ProjectStatus.ACTIVE:
        raise GuardFailedError(f"project '{project.name}' is archived; it takes no new missions")
    if len(instructions) > 4000:
        raise RoadmapError("instructions are at most 4000 characters")
    busy = session.scalars(
        select(Roadmap).where(
            Roadmap.project_id == project.id, Roadmap.status == RoadmapStatus.PLANNING
        )
    ).first()
    if busy is not None:
        if utcnow() - busy.updated_at < STALE_AFTER:
            raise RoadmapError("a roadmap is already being prepared for this project")
        # Its process ended without an answer (a planning run lasts 30 minutes at most).
        busy.status = RoadmapStatus.FAILED
        busy.error = "interrupted: no answer from the Project Manager"
    roadmap = Roadmap(
        project_id=project.id,
        spec_path=check_spec_path(project, spec),
        instructions=instructions.strip(),
        decided_by=None,
    )
    session.add(roadmap)
    session.flush()
    record_event(
        session,
        "roadmap.requested",
        {"roadmap_id": roadmap.id, "spec": roadmap.spec_path, "by": actor},
        project_id=project.id,
    )
    return roadmap


async def propose_roadmap(services: Any, roadmap_id: str, *, max_rounds: int = 2) -> Roadmap:
    """Have the Project Manager read the document and propose the missions."""
    feedback: str | None = None
    stop_reason = f"no valid proposal after {max_rounds} attempts"
    for _round in range(max_rounds):
        with write_session(services.session_factory) as s:
            roadmap = get_roadmap(s, roadmap_id)
            if roadmap.status is not RoadmapStatus.PLANNING:
                raise RoadmapError(f"roadmap is {roadmap.status}; it is not being prepared")
            project = s.get_one(Project, roadmap.project_id)
            prompt = roadmap_prompt(project, roadmap, feedback)
            project_id = project.id
        try:
            result, run_id = await run_read_only(
                services,
                project_id=project_id,
                prompt=prompt,
                schema=proposal_schema(),
                purpose="roadmap",
            )
        except SADSError as exc:  # no provider can run the Project Manager now
            feedback, stop_reason = str(exc)[:4000], "the Project Manager could not run"
            break
        try:
            if not result.ok:
                raise RoadmapError(result.error or "the Project Manager failed")
            proposal = RoadmapProposal.model_validate(
                result.structured or extract_json(result.summary)
            )
        except (ValueError, ValidationError, RoadmapError) as exc:
            feedback = str(exc)[:4000]
            if result.error.startswith(REPO_MODIFIED):
                stop_reason = "stopped"  # a policy breach is not retried
                break
            if result.transient:
                why = LABELS[result.pause.reason] if result.pause else "unavailable"
                stop_reason = f"provider unavailable ({why}); try again later"
                break
            continue
        with write_session(services.session_factory) as s:
            roadmap = get_roadmap(s, roadmap_id)
            roadmap.status = RoadmapStatus.PROPOSED
            roadmap.proposal = proposal.model_dump()
            roadmap.run_id = run_id
            roadmap.error = ""
            record_event(
                s,
                "roadmap.proposed",
                {
                    "roadmap_id": roadmap.id,
                    "spec": roadmap.spec_path,
                    "missions": len(proposal.missions),
                },
                project_id=roadmap.project_id,
            )
            s.commit()
            s.refresh(roadmap)
            return roadmap
    with write_session(services.session_factory) as s:
        roadmap = get_roadmap(s, roadmap_id)
        roadmap.status = RoadmapStatus.FAILED
        roadmap.error = f"{stop_reason}: {feedback}"[:10_000]
        record_event(
            s,
            "roadmap.failed",
            {"roadmap_id": roadmap.id, "spec": roadmap.spec_path, "error": roadmap.error[:500]},
            project_id=roadmap.project_id,
        )
        s.commit()
    raise RoadmapError(f"{stop_reason}: {feedback}")


def _proposed(session: Session, roadmap_id: str) -> Roadmap:
    roadmap = get_roadmap(session, roadmap_id)
    if roadmap.status is not RoadmapStatus.PROPOSED:
        raise RoadmapError(f"roadmap is {roadmap.status}; only a proposed roadmap can change")
    return roadmap


def edit_roadmap(session: Session, roadmap_id: str, proposal: dict[str, Any]) -> Roadmap:
    """Replace the proposed missions with the person's version."""
    roadmap = _proposed(session, roadmap_id)
    try:
        checked = RoadmapProposal.model_validate(proposal)
    except ValidationError as exc:
        raise RoadmapError(str(exc)) from exc
    roadmap.proposal = checked.model_dump()
    session.flush()
    return roadmap


def approve_roadmap(session: Session, roadmap_id: str, *, actor: str) -> list[QueuedMission]:
    """Put the proposed missions at the end of the project's queue, in order."""
    roadmap = _proposed(session, roadmap_id)
    project = session.get_one(Project, roadmap.project_id)
    proposal = RoadmapProposal.model_validate(roadmap.proposal or {})
    items = add_goals(
        session,
        project,
        [(m.title, m.goal) for m in proposal.missions],
        actor=actor,
        roadmap_id=roadmap.id,
    )
    roadmap.status = RoadmapStatus.APPROVED
    roadmap.decided_by, roadmap.decided_at = actor, utcnow()
    append_audit(
        session,
        actor=actor,
        action="roadmap.approve",
        decision=AuditDecision.ALLOW,
        target=roadmap.spec_path,
        reason=f"{len(items)} missions queued",
        project_id=project.id,
    )
    record_event(
        session,
        "roadmap.approved",
        {"roadmap_id": roadmap.id, "missions": len(items), "by": actor},
        project_id=project.id,
    )
    return items


def reject_roadmap(session: Session, roadmap_id: str, *, actor: str, reason: str = "") -> Roadmap:
    roadmap = _proposed(session, roadmap_id)
    roadmap.status = RoadmapStatus.REJECTED
    roadmap.decided_by, roadmap.decided_at = actor, utcnow()
    record_event(
        session,
        "roadmap.rejected",
        {"roadmap_id": roadmap.id, "by": actor, "reason": reason[:500]},
        project_id=roadmap.project_id,
    )
    session.flush()
    return roadmap
