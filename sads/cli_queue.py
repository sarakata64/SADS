"""``sads queue`` and ``sads roadmap``: missions that start one after another, and the
list of missions the Project Manager proposes from a specification."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import typer
from sqlalchemy.orm import Session

from sads.core.errors import SADSError
from sads.core.settings import Settings

queue_app = typer.Typer(
    help="Missions that start one after another, each once the one before is delivered.",
    no_args_is_help=True,
)
roadmap_app = typer.Typer(
    help="Let the Project Manager propose the missions a specification calls for.",
    no_args_is_help=True,
)


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(code=1)


@contextmanager
def _session() -> Iterator[tuple[Settings, Session]]:
    from sads.db.session import create_db_engine, create_session_factory, write_session

    settings = Settings()
    engine = create_db_engine(settings.effective_database_url)
    try:
        with write_session(create_session_factory(engine)) as s:
            yield settings, s
    except SADSError as exc:
        raise _fail(exc) from exc
    finally:
        engine.dispose()


def _do[T](work: Callable[[Settings, Session], T]) -> T:
    with _session() as (settings, s):
        result = work(settings, s)
        s.commit()
        return result


def _one_line(text: str, width: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"


def _show_queue(s: Session, project_id: str) -> None:
    from sads.orchestrator.queue import queue_state

    state = queue_state(s, project_id)
    if state.blocked_by is not None:
        m = state.blocked_by
        typer.echo(
            f"open mission {m.id[:8]} ({m.status.value}): {_one_line(m.goal, 60)}\n"
            "  the next one starts when it is delivered or cancelled"
        )
    if state.paused:
        typer.echo("scheduling is paused: nothing starts (sads scheduler resume)")
    if not state.waiting:
        typer.echo("no mission waiting")
    for n, item in enumerate(state.waiting, start=1):
        label = item.title or _one_line(item.goal)
        typer.echo(f"{n:>3}. {item.id}  {label}")


@queue_app.command("list")
def queue_list(project: str) -> None:
    """What waits, in order, and what the next mission waits for."""
    from sads.projects.registry import get_project

    with _session() as (_settings, s):
        _show_queue(s, get_project(s, project).id)


@queue_app.command("add")
def queue_add(
    project: str,
    goals: Annotated[list[str] | None, typer.Argument(help="One goal per argument.")] = None,
    file: Annotated[
        Path | None,
        typer.Option("--file", "-f", help="A text file: one goal per paragraph."),
    ] = None,
) -> None:
    """Add goals at the end of the queue. The first starts as soon as nothing is open."""
    from sads.orchestrator.queue import add_goals
    from sads.projects.registry import get_project

    texts = list(goals or [])
    if file is not None:
        try:
            body = file.read_text(encoding="utf-8")
        except OSError as exc:
            raise _fail(exc) from exc
        texts += [p.strip() for p in body.replace("\r\n", "\n").split("\n\n") if p.strip()]
    if not texts:
        raise _fail(ValueError("give goals, or --file"))

    def work(settings: Settings, s: Session) -> str:
        p = get_project(s, project)
        add_goals(s, p, [("", t) for t in texts], actor=settings.human_actor)
        return p.id

    project_id = _do(work)
    typer.echo(f"{len(texts)} added")
    with _session() as (_settings, s):
        _show_queue(s, project_id)


@queue_app.command("move")
def queue_move(item_id: str, place: Annotated[int, typer.Argument(min=1)]) -> None:
    """Move a waiting mission to a place in the queue (1 starts next)."""
    from sads.orchestrator.queue import edit_item

    def work(settings: Settings, s: Session) -> str:
        return edit_item(s, item_id, actor=settings.human_actor, index=place - 1).project_id

    project_id = _do(work)
    with _session() as (_settings, s):
        _show_queue(s, project_id)


@queue_app.command("remove")
def queue_remove(item_id: str) -> None:
    """Take a waiting mission out of the queue."""
    from sads.orchestrator.queue import remove_item

    _do(lambda settings, s: remove_item(s, item_id, actor=settings.human_actor))
    typer.echo("removed")


def _print_roadmap(roadmap: Any) -> None:
    typer.echo(f"roadmap {roadmap.id}  {roadmap.status.value}  from {roadmap.spec_path}")
    if roadmap.error:
        typer.echo(f"error: {roadmap.error}")
    proposal = roadmap.proposal or {}
    if proposal.get("summary"):
        typer.echo(_one_line(proposal["summary"], 300))
    for n, m in enumerate(proposal.get("missions", []), start=1):
        phase = f"[{m['phase']}] " if m.get("phase") else ""
        typer.echo(f"{n:>3}. {phase}{m['title']}\n     {_one_line(m['goal'], 160)}")


@roadmap_app.command("propose")
def roadmap_propose(
    project: str,
    spec: Annotated[str, typer.Argument(help="The document, as a path in the repository.")],
    instructions: Annotated[
        str, typer.Option(help="What to take into account, such as 'phase 1 only'.")
    ] = "",
) -> None:
    """Have the Project Manager read SPEC (read-only) and propose the missions."""
    from sads.db.session import create_db_engine, create_session_factory, write_session
    from sads.orchestrator.dispatch import create_agent_services
    from sads.orchestrator.roadmap import get_roadmap, propose_roadmap, request_roadmap
    from sads.projects.registry import get_project

    def work(settings: Settings, s: Session) -> str:
        p = get_project(s, project)
        return request_roadmap(s, p, spec, actor=settings.human_actor, instructions=instructions).id

    roadmap_id = _do(work)
    typer.echo(f"the Project Manager is reading {spec} (a few minutes)…")
    settings = Settings()
    engine = create_db_engine(settings.effective_database_url)
    factory = create_session_factory(engine)
    try:
        services = create_agent_services(settings, factory)
        asyncio.run(propose_roadmap(services, roadmap_id))
        with write_session(factory) as s:
            _print_roadmap(get_roadmap(s, roadmap_id))
    except SADSError as exc:
        raise _fail(exc) from exc
    finally:
        engine.dispose()
    typer.echo(
        f"review it (sads roadmap edit {roadmap_id} FILE to change it), then: "
        f"sads roadmap approve {roadmap_id}"
    )


@roadmap_app.command("show")
def roadmap_show(roadmap_id: str) -> None:
    from sads.orchestrator.roadmap import get_roadmap

    with _session() as (_settings, s):
        _print_roadmap(get_roadmap(s, roadmap_id))


@roadmap_app.command("export")
def roadmap_export(roadmap_id: str, file: Path) -> None:
    """Write the proposal to a JSON file, to edit it."""
    from sads.orchestrator.roadmap import get_roadmap

    with _session() as (_settings, s):
        proposal = get_roadmap(s, roadmap_id).proposal or {}
    file.write_text(json.dumps(proposal, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    typer.echo(f"written to {file}; edit it, then: sads roadmap edit {roadmap_id} {file}")


@roadmap_app.command("edit")
def roadmap_edit(roadmap_id: str, file: Path) -> None:
    """Replace the proposed missions with the content of a JSON file (see export)."""
    from sads.orchestrator.roadmap import edit_roadmap

    try:
        proposal = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _fail(exc) from exc
    roadmap = _do(lambda _settings, s: edit_roadmap(s, roadmap_id, proposal))
    _print_roadmap(roadmap)


@roadmap_app.command("approve")
def roadmap_approve(roadmap_id: str) -> None:
    """Put the proposed missions in the project's queue, in order."""
    from sads.orchestrator.roadmap import approve_roadmap

    def work(settings: Settings, s: Session) -> str:
        return approve_roadmap(s, roadmap_id, actor=settings.human_actor)[0].project_id

    project_id = _do(work)
    with _session() as (_settings, s):
        _show_queue(s, project_id)
    typer.echo("they start one after another while the scheduler runs (sads up)")


@roadmap_app.command("reject")
def roadmap_reject(roadmap_id: str, reason: str = "") -> None:
    from sads.orchestrator.roadmap import reject_roadmap

    _do(
        lambda settings, s: reject_roadmap(s, roadmap_id, actor=settings.human_actor, reason=reason)
    )
    typer.echo("rejected")
