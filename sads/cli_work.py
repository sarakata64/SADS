"""CLI commands for projects, missions and tasks. They call the same services as the API."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from sads import services
from sads.core.enums import TaskState
from sads.core.errors import SADSError
from sads.core.settings import Settings
from sads.db.models import Mission, Project
from sads.db.session import create_db_engine, create_session_factory, write_session
from sads.orchestrator.missions import mission_tasks, summarize
from sads.projects.config import dump_project_config
from sads.projects.registry import get_project, set_task_budget, task_budget

project_app = typer.Typer(help="Register and inspect projects.", no_args_is_help=True)
mission_app = typer.Typer(help="Create, plan, approve and cancel missions.", no_args_is_help=True)
task_app = typer.Typer(help="Inspect and steer tasks.", no_args_is_help=True)
approval_app = typer.Typer(help="Review and decide approval requests.", no_args_is_help=True)


@contextmanager
def _db(write: bool = False) -> Iterator[tuple[Session, Settings]]:
    settings = Settings()
    engine = create_db_engine(settings.effective_database_url)
    factory = create_session_factory(engine)
    session = write_session(factory) if write else factory()
    try:
        yield session, settings
    except SADSError as exc:
        session.rollback()
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        session.close()
        engine.dispose()


def _load(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    if not isinstance(data, dict):
        raise typer.BadParameter(f"{path} must contain an object")
    return data


# --- projects --------------------------------------------------------------------------


@project_app.command("scan")
def project_scan(path: Path) -> None:
    """Analyse a repository (read-only) and print the proposed configuration."""
    report = services.scan(str(path))
    typer.echo(f"path:     {report.path}")
    typer.echo(
        f"git:      {'yes' if report.is_git_repo else 'no'}  branch: {report.current_branch}"
    )
    typer.echo(
        f"files:    {report.file_count}{'+' if report.truncated else ''}  dirty: {report.dirty}"
    )
    typer.echo(f"stacks:   {', '.join(s.stack for s in report.stacks) or '-'}")
    for warning in report.warnings:
        typer.echo(f"warning:  {warning}")
    typer.echo("\nproposed .sads/project.yaml:\n")
    typer.echo(dump_project_config(report.proposed_config))


@project_app.command("add")
def project_add(
    path: Path,
    config_file: Annotated[
        Path | None, typer.Option("--config", help="Reviewed project.yaml to use.")
    ] = None,
    write_config: Annotated[
        bool, typer.Option(help="Write the reviewed config into the repository.")
    ] = False,
    accept_proposal: Annotated[
        bool, typer.Option(help="Use the scan proposal as is (it is shown first).")
    ] = False,
) -> None:
    """Register a repository as a SADS project."""
    config: dict[str, Any] | None = None
    if config_file is not None:
        config = _load(config_file)
    elif accept_proposal:
        report = services.scan(str(path))
        typer.echo(dump_project_config(report.proposed_config))
        config = report.proposed_config.model_dump(mode="json")
    with _db(write=True) as (session, settings):
        project = services.add_project(
            session, settings, str(path), config=config, write_config=write_config
        )
        session.commit()
        typer.echo(f"registered project '{project.name}' ({project.id})")


@project_app.command("templates")
def project_templates() -> None:
    """List the project templates 'sads project init' can start from."""
    from sads.projects.templates import list_templates

    for template in list_templates():
        typer.echo(f"{template.name:<18} {template.description}")


@project_app.command("init")
def project_init(
    path: Path,
    template: Annotated[str, typer.Option(help="Template name (see 'sads project templates').")],
    name: Annotated[str | None, typer.Option(help="Project name (default: folder name).")] = None,
    description: Annotated[
        str, typer.Option(help="One or two sentences: what it is, for whom. Agents read it.")
    ] = "",
    commit: Annotated[
        bool, typer.Option(help="Commit the new files (with your own git identity).")
    ] = True,
    register: Annotated[bool, typer.Option(help="Register the project with SADS.")] = True,
) -> None:
    """Start a project from a template: folder, git repository, gate, SADS configuration."""
    from sads.projects.templates import init_project

    try:
        files = init_project(path, template, name=name, description=description, commit=commit)
    except SADSError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for rel in files:
        typer.echo(f"created  {rel.as_posix()}")
    if not commit:
        typer.echo("not committed: review, commit, then 'sads project add " + str(path) + "'")
        return
    if not register:
        typer.echo("committed; register it with: sads project add " + str(path))
        return
    with _db(write=True) as (session, settings):
        project = services.add_project(
            session, settings, str(path), config=None, write_config=False
        )
        session.commit()
        typer.echo(f"registered project '{project.name}' ({project.id})")
    typer.echo(f'next: sads mission create {project.name} "<your goal>"')


@project_app.command("check")
def project_check(
    path: Annotated[Path, typer.Argument(help="The repository (default: here).")] = Path("."),
    gate: Annotated[
        list[str] | None,
        typer.Option("--gate", help="Run only this gate (repeatable). Default: all mandatory."),
    ] = None,
    base: Annotated[
        str | None,
        typer.Option(help="Commit the secret scan compares with (default: the fork point)."),
    ] = None,
) -> None:
    """Run the project's gates as SADS does: for your own changes, or in CI. Exit code 1
    when any gate does not pass. Needs no SADS database."""
    import asyncio

    from sads.quality.check import check_repo
    from sads.quality.gates import tail

    repo = path.resolve()
    if not repo.is_dir():
        typer.echo(f"error: {repo} is not a folder", err=True)
        raise typer.Exit(code=2)
    logs = Settings().logs_dir
    try:
        report = asyncio.run(check_repo(repo, logs, only=gate, base=base))
    except SADSError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(f"project {report.project}: commit {report.commit[:12]}, base {report.base[:12]}")
    for o in report.outcomes:
        mark = "passed" if o.passed else o.status.value.upper()
        code = "" if o.exit_code in (None, 0) else f"  exit {o.exit_code}"
        typer.echo(f"  {mark:<8} {o.gate:<20} {o.duration_s:>7.1f} s{code}")
    for o in report.outcomes:
        if not o.passed:
            typer.echo(f"\n--- {o.gate}: {o.detail or o.command} ---\n{tail(o.log_path)}")
    passed = sum(o.passed for o in report.outcomes)
    failed = len(report.outcomes) - passed
    typer.echo(f"\n{passed} passed, {failed} not passed; logs in {logs / 'gates'}")
    if failed:
        raise typer.Exit(code=1)


@project_app.command("list")
def project_list() -> None:
    with _db() as (session, _):
        for p in session.scalars(select(Project).order_by(Project.name)):
            status, level = p.status.value, p.classification.value
            typer.echo(f"{p.id}  {p.name:<24} {status:<9} {level:<13} {p.repo_path}")


@project_app.command("show")
def project_show(ref: str) -> None:
    with _db() as (session, _):
        p = get_project(session, ref)
        typer.echo(
            yaml.safe_dump(
                {"id": p.id, "path": p.repo_path, **p.config}, sort_keys=False, allow_unicode=True
            )
        )


@project_app.command("budget")
def project_budget(
    ref: str,
    usd: Annotated[
        float | None, typer.Option("--usd", help="Limit per agent session, in USD.")
    ] = None,
    unlimited: Annotated[bool, typer.Option("--unlimited", help="No per-task limit.")] = False,
    from_file: Annotated[
        bool, typer.Option("--from-file", help="Use the value of .sads/project.yaml again.")
    ] = False,
) -> None:
    """Show or choose the per-task budget, without changing the repository."""
    if sum([usd is not None, unlimited, from_file]) > 1:
        raise typer.BadParameter("choose one of --usd, --unlimited, --from-file")
    with _db(write=True) as (session, settings):
        p = get_project(session, ref)
        if usd is not None or unlimited or from_file:
            set_task_budget(
                session, p, follow_file=from_file, per_task_usd=usd, actor=settings.human_actor
            )
            session.commit()
        value = task_budget(p)
        source = ".sads/project.yaml" if p.budget_override is None else "SADS"
        shown = "no limit" if value is None else f"{value:g} USD"
        typer.echo(f"{p.name}: per-task budget {shown} (set in {source})")


# --- missions --------------------------------------------------------------------------


@mission_app.command("create")
def mission_create(project: str, goal: str) -> None:
    with _db(write=True) as (session, _):
        mission = services.create_mission(session, project, goal)
        session.commit()
        typer.echo(mission.id)


@mission_app.command("plan")
def mission_plan(mission_id: str, plan_file: Path) -> None:
    """Attach a task plan (YAML or JSON) to a mission."""
    with _db(write=True) as (session, _):
        tasks = services.attach_plan(session, mission_id, _load(plan_file))
        session.commit()
        for task in tasks:
            typer.echo(f"{task.id}  {task.plan_key:<20} {task.role:<20} {task.title}")
        typer.echo("plan attached; approve it with: sads mission approve " + mission_id)


@mission_app.command("approve")
def mission_approve(mission_id: str, reason: str = "") -> None:
    with _db(write=True) as (session, settings):
        services.approve_plan(session, settings, mission_id, reason)
        session.commit()
        typer.echo("approved")


@mission_app.command("cancel")
def mission_cancel(mission_id: str, reason: str = "") -> None:
    with _db(write=True) as (session, settings):
        count = services.cancel_mission(session, settings, mission_id, reason)
        session.commit()
        typer.echo(f"cancelled ({count} open tasks)")


@mission_app.command("list")
def mission_list(project: str | None = None) -> None:
    with _db() as (session, _):
        stmt = select(Mission).order_by(Mission.created_at.desc())
        if project:
            stmt = stmt.where(Mission.project_id == get_project(session, project).id)
        for m in session.scalars(stmt):
            typer.echo(f"{m.id}  {m.status.value:<24} {m.goal[:70]}")


@mission_app.command("show")
def mission_show(mission_id: str) -> None:
    with _db() as (session, _):
        mission = services.get_mission(session, mission_id)
        typer.echo(json.dumps(summarize(session, mission)))
        for t in mission_tasks(session, mission):
            typer.echo(f"{t.id}  {t.state.value:<17} {t.role:<20} {t.title}")


# --- tasks -----------------------------------------------------------------------------


@task_app.command("list")
def task_list(
    project: str | None = None, mission: str | None = None, state: TaskState | None = None
) -> None:
    with _db() as (session, _):
        project_id = get_project(session, project).id if project else None
        for t in services.list_tasks(
            session, project_id=project_id, mission_id=mission, state=state
        ):
            typer.echo(
                f"{t.id}  {t.state.value:<17} a{t.attempt}/{t.max_attempts} {t.role:<20} {t.title}"
            )


@task_app.command("show")
def task_show(task_id: str) -> None:
    with _db() as (session, _):
        t = services.get_task(session, task_id)
        info = {
            "id": t.id,
            "state": t.state.value,
            "role": t.role,
            "title": t.title,
            "attempt": f"{t.attempt}/{t.max_attempts}",
            "depends_on": services.task_dependencies(session, task_id),
            "required_gates": t.required_gates,
            "branch": t.branch,
            "head_commit": t.head_commit,
            "last_error": t.last_error,
        }
        typer.echo(yaml.safe_dump(info, sort_keys=False, allow_unicode=True))


@task_app.command("cancel")
def task_cancel(task_id: str, reason: str = "") -> None:
    with _db(write=True) as (session, settings):
        services.cancel_task(session, settings, task_id, reason)
        session.commit()
        typer.echo("cancelled")


@task_app.command("requeue")
def task_requeue(task_id: str, reason: str = "") -> None:
    with _db(write=True) as (session, settings):
        services.requeue_task(session, settings, task_id, reason)
        session.commit()
        typer.echo("requeued")


@mission_app.command("verify")
def mission_verify(mission_id: str) -> None:
    """Re-run the gates on the mission's integration commit (required before delivery)."""
    import asyncio

    settings = Settings()
    engine = create_db_engine(settings.effective_database_url)
    try:
        outcome = asyncio.run(
            services.verify_mission(settings, create_session_factory(engine), mission_id)
        )
    except SADSError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()
    for gate, status in outcome.results.items():
        typer.echo(f"{status:<8} {gate}")
    if not outcome.passed:
        typer.echo(outcome.report, err=True)
        typer.echo(f"verification failed at {outcome.commit[:12]}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"verified at {outcome.commit[:12]}; next: sads mission deliver {mission_id}")


@mission_app.command("deliver")
def mission_deliver(mission_id: str) -> None:
    """Request approval to deliver a completed mission, or deliver it once approved."""
    with _db(write=True) as (session, settings):
        outcome = services.deliver_mission(session, settings, mission_id)
        session.commit()
        if outcome.delivered:
            typer.echo(f"delivered: default branch now at {outcome.commit}")
        else:
            typer.echo(f"approval required: {outcome.approval.id} (commit {outcome.commit[:12]})")
            typer.echo(f"review it, then: sads approval approve {outcome.approval.id}")
            typer.echo(f"and run again: sads mission deliver {mission_id}")


# --- approvals -------------------------------------------------------------------------


@approval_app.command("list")
def approval_list(
    pending: Annotated[bool, typer.Option(help="Only pending requests.")] = False,
) -> None:
    from sads.core.enums import ApprovalStatus

    with _db() as (session, _):
        rows = services.list_approvals(session, ApprovalStatus.PENDING if pending else None)
        if not rows:
            typer.echo("no approvals")
        for a in rows:
            typer.echo(f"{a.id}  {a.status.value:<9} {a.kind.value:<18} {json.dumps(a.payload)}")


@approval_app.command("approve")
def approval_approve(approval_id: str, reason: str = "") -> None:
    with _db(write=True) as (session, settings):
        services.decide_approval(session, settings, approval_id, approve=True, reason=reason)
        session.commit()
        typer.echo("approved")


@approval_app.command("reject")
def approval_reject(approval_id: str, reason: str = "") -> None:
    with _db(write=True) as (session, settings):
        services.decide_approval(session, settings, approval_id, approve=False, reason=reason)
        session.commit()
        typer.echo("rejected")


# --- audit ----------------------------------------------------------------------------

audit_app = typer.Typer(help="Audit log.", no_args_is_help=True)


@audit_app.command("verify")
def audit_verify() -> None:
    """Check the audit log's hash chain: any edited, deleted or reordered row is reported."""
    with _db() as (session, _):
        report = services.verify_audit(session)
    if report.ok:
        typer.echo(f"audit chain intact ({report.checked} records)")
        return
    typer.echo(
        f"audit chain BROKEN at seq {report.first_broken_seq} after {report.checked} "
        f"valid records: {report.detail}",
        err=True,
    )
    raise typer.Exit(code=2)


# --- knowledge and metrics ------------------------------------------------------------

knowledge_app = typer.Typer(help="Knowledge base.", no_args_is_help=True)


@knowledge_app.command("search")
def knowledge_search(
    query: str,
    project: Annotated[str | None, typer.Option(help="Also search this project.")] = None,
    limit: int = 10,
) -> None:
    """Search global knowledge and, with --project, that project's knowledge."""
    with _db() as (session, _):
        hits = services.search_knowledge(session, query, project, limit)
        if not hits:
            typer.echo("no match")
        for hit in hits:
            typer.echo(f"{hit.doc.id}  [{hit.doc.scope}] {hit.doc.title}")
            typer.echo(f"    {hit.snippet}")


@knowledge_app.command("list")
def knowledge_list(project: Annotated[str | None, typer.Option()] = None) -> None:
    with _db() as (session, _):
        for doc in services.list_knowledge(session, project):
            typer.echo(f"{doc.id}  {doc.scope:<40} {doc.kind:<6} {doc.source:<9} {doc.title}")


@knowledge_app.command("reindex")
def knowledge_reindex(
    project: Annotated[str | None, typer.Option(help="Project; default: global.")] = None,
) -> None:
    """Re-index committed .sads/knowledge (a project) or SADS's global knowledge."""
    with _db(write=True) as (session, _):
        report = services.reindex_knowledge(session, project)
        session.commit()
    typer.echo(
        f"added {report.added}, updated {report.updated}, removed {report.removed}, "
        f"unchanged {report.unchanged}"
    )


@knowledge_app.command("promote")
def knowledge_promote(doc_id: str) -> None:
    """Request promotion of a project entry to global knowledge (needs approval)."""
    with _db(write=True) as (session, settings):
        approval = services.promote_knowledge(session, settings, doc_id)
        session.commit()
    typer.echo(f"approval requested: {approval.id}; approve it with 'sads approval approve'")


def metrics_command(days: Annotated[int, typer.Option(min=1, max=365)] = 7) -> None:
    """Run success rates, durations, gate pass rates and queue depth."""
    with _db() as (session, _):
        m = services.metrics(session, days)
    typer.echo(f"since {m.since:%Y-%m-%d %H:%M} UTC")
    typer.echo("queue: " + ", ".join(f"{k}={v}" for k, v in m.queue.items()))
    for r in m.runs:
        rate = "-" if r.success_rate is None else f"{r.success_rate:.0%}"
        avg = "-" if r.avg_duration_s is None else f"{r.avg_duration_s:.1f}s"
        typer.echo(
            f"run  {r.role:<20} {r.provider_id}/{r.model:<20} n={r.runs} ok={rate} avg={avg}"
        )
    for g in m.gates:
        rate = "-" if g.pass_rate is None else f"{g.pass_rate:.0%}"
        typer.echo(f"gate {g.gate:<20} n={g.runs} pass={rate} skipped={g.skipped}")
