"""Knowledge base: indexing, scoped full-text search, lessons and promotion.

Scopes
    ``project:<id>`` for a project's knowledge, ``global`` for knowledge shared by all
    projects. Every search filters on ``scope IN (project:<current>, global)`` inside
    the SQL query itself, so one project's knowledge cannot leak into another's results
    or prompts.
Sources
    ``repo``: Markdown committed under ``.sads/knowledge/`` on the project's default
    branch (uncommitted files are never indexed). ``global``: Markdown shipped with
    SADS in ``knowledge/global/``. ``captured``: lessons SADS records when a task
    succeeds after a failure. ``promoted``: a project entry copied to ``global`` after a
    human approved the request.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from sads.core.enums import ApprovalKind, ApprovalStatus
from sads.core.errors import GuardFailedError, NotFoundError
from sads.db.models import Approval, KnowledgeDoc, Project, Task
from sads.orchestrator.events import record_event
from sads.vcs.git import run_git

GLOBAL = "global"
KNOWLEDGE_DIR = ".sads/knowledge"
MAX_DOC_CHARS = 100_000
SHIPPED_GLOBAL_DIR = Path(__file__).resolve().parents[2] / "knowledge" / "global"


def project_scope(project_id: str) -> str:
    return f"project:{project_id}"


def _sha(text_: str) -> str:
    return hashlib.sha256(text_.encode("utf-8")).hexdigest()


def _title(body: str, fallback: str) -> str:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()[:300]
    return fallback[:300]


# --- low-level index maintenance ----------------------------------------------------


def _fts_put(session: Session, doc: KnowledgeDoc) -> None:
    session.execute(text("DELETE FROM knowledge_fts WHERE doc_id = :id"), {"id": doc.id})
    session.execute(
        text(
            "INSERT INTO knowledge_fts (doc_id, scope, title, body) "
            "VALUES (:id, :scope, :title, :body)"
        ),
        {"id": doc.id, "scope": doc.scope, "title": doc.title, "body": doc.body},
    )


def _fts_delete(session: Session, doc_id: str) -> None:
    session.execute(text("DELETE FROM knowledge_fts WHERE doc_id = :id"), {"id": doc_id})


def save(session: Session, doc: KnowledgeDoc) -> KnowledgeDoc:
    doc.body = doc.body[:MAX_DOC_CHARS]
    doc.sha = _sha(doc.title + "\n" + doc.body)
    session.add(doc)
    session.flush()
    _fts_put(session, doc)
    return doc


def remove(session: Session, doc: KnowledgeDoc) -> None:
    _fts_delete(session, doc.id)
    session.delete(doc)
    session.flush()


def _sync(
    session: Session,
    scope: str,
    source: str,
    files: dict[str, str],
    project_id: str | None = None,
) -> IndexReport:
    """Make the indexed ``source`` documents of ``scope`` equal to ``files`` (path → text)."""
    existing = {
        d.path: d
        for d in session.scalars(
            select(KnowledgeDoc).where(KnowledgeDoc.scope == scope, KnowledgeDoc.source == source)
        )
    }
    report = IndexReport()
    for path, body in sorted(files.items()):
        title = _title(body, Path(path).stem.replace("-", " ").replace("_", " "))
        doc = existing.pop(path, None)
        if doc is not None and doc.sha == _sha(title + "\n" + body[:MAX_DOC_CHARS]):
            report.unchanged += 1
            continue
        if doc is None:
            doc = KnowledgeDoc(scope=scope, project_id=project_id, source=source, path=path)
            report.added += 1
        else:
            report.updated += 1
        doc.title, doc.body = title, body
        save(session, doc)
    for doc in existing.values():
        remove(session, doc)
        report.removed += 1
    return report


@dataclass
class IndexReport:
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0


# --- sources ------------------------------------------------------------------------


def committed_knowledge(repo: Path, ref: str) -> dict[str, str]:
    """Markdown files under ``.sads/knowledge`` as committed on ``ref``."""
    listing = run_git(repo, "ls-tree", "-r", "--name-only", ref, "--", KNOWLEDGE_DIR, check=False)
    files: dict[str, str] = {}
    for path in listing.stdout.splitlines():
        if path.lower().endswith(".md"):
            shown = run_git(repo, "show", f"{ref}:{path}", check=False)
            if shown.returncode == 0:
                files[path] = shown.stdout
    return files


def index_project(session: Session, project: Project) -> IndexReport:
    files = committed_knowledge(Path(project.repo_path), project.default_branch)
    return _sync(session, project_scope(project.id), "repo", files, project.id)


def index_global(session: Session, directory: Path = SHIPPED_GLOBAL_DIR) -> IndexReport:
    files = (
        {
            p.relative_to(directory).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(directory.rglob("*.md"))
            if p.name.lower() != "readme.md"
        }
        if directory.is_dir()
        else {}
    )
    return _sync(session, GLOBAL, "global", files)


# --- search -------------------------------------------------------------------------


@dataclass
class Hit:
    doc: KnowledgeDoc
    snippet: str
    rank: float


_WORD = re.compile(r"\w{2,}", re.UNICODE)


def fts_query(query: str, max_terms: int = 12) -> str | None:
    """User text → a safe FTS5 query: quoted terms joined by OR (no FTS syntax passes)."""
    terms = list(dict.fromkeys(w.lower() for w in _WORD.findall(query)))[:max_terms]
    return " OR ".join(f'"{t}"' for t in terms) or None


def search(session: Session, query: str, *, project_id: str | None, limit: int = 10) -> list[Hit]:
    """Search global knowledge and, when given, that one project's knowledge."""
    match = fts_query(query)
    if match is None:
        return []
    scopes = [GLOBAL] + ([project_scope(project_id)] if project_id else [])
    # A static query: without a project, both scope parameters are "global".
    rows = session.execute(
        text(
            "SELECT doc_id, snippet(knowledge_fts, 3, '[', ']', ' … ', 16) AS snip, "
            "bm25(knowledge_fts, 0, 0, 4.0, 1.0) AS rank "
            "FROM knowledge_fts WHERE knowledge_fts MATCH :match "
            "AND scope IN (:global, :project) ORDER BY rank LIMIT :limit"
        ),
        {"match": match, "global": GLOBAL, "project": scopes[-1], "limit": limit},
    ).all()
    ids = [r[0] for r in rows]
    docs = {d.id: d for d in session.scalars(select(KnowledgeDoc).where(KnowledgeDoc.id.in_(ids)))}
    hits = []
    for doc_id, snip, rank in rows:
        doc = docs.get(doc_id)
        # Defence in depth: the scope filter is already in SQL.
        if doc is not None and doc.scope in scopes:
            hits.append(Hit(doc, snip, float(rank)))
    return hits


def knowledge_for_prompt(
    session: Session, task: Task, *, limit: int = 3, max_chars: int = 6000
) -> list[tuple[str, str]]:
    """The most relevant entries for a task, as (title, excerpt), within its scope."""
    hits = search(session, f"{task.title} {task.spec}", project_id=task.project_id, limit=limit)
    out: list[tuple[str, str]] = []
    budget = max_chars
    for hit in hits:
        excerpt = hit.doc.body[: min(2500, budget)]
        if not excerpt:
            break
        out.append((hit.doc.title, excerpt))
        budget -= len(excerpt)
    return out


# --- lessons ------------------------------------------------------------------------


def capture_lesson(session: Session, task: Task, failure: str) -> KnowledgeDoc | None:
    """Record what went wrong and how the next attempt fixed it, once per task."""
    if not failure.strip():
        return None
    existing = session.scalar(
        select(KnowledgeDoc).where(
            KnowledgeDoc.task_id == task.id, KnowledgeDoc.source == "captured"
        )
    )
    if existing is not None:
        return existing
    body = (
        f"# Lesson: {task.title}\n\n"
        f"Role: {task.role}. Succeeded at attempt {task.attempt} of {task.max_attempts}.\n\n"
        f"## What failed\n\n{failure.strip()[:4000]}\n\n"
        f"## What worked\n\n{(task.handoff or '(no summary)').strip()[:4000]}\n"
    )
    doc = save(
        session,
        KnowledgeDoc(
            scope=project_scope(task.project_id),
            project_id=task.project_id,
            kind="lesson",
            source="captured",
            path=f"lessons/{task.id}.md",
            title=f"Lesson: {task.title}"[:300],
            body=body,
            task_id=task.id,
        ),
    )
    record_event(
        session,
        "knowledge.lesson_captured",
        {"doc_id": doc.id, "task_id": task.id},
        project_id=task.project_id,
    )
    return doc


def edit(session: Session, doc_id: str, *, title: str, body: str, actor: str) -> KnowledgeDoc:
    """Humans edit captured lessons and promoted entries. Repository and shipped files
    are edited where they live, then re-indexed."""
    doc = session.get(KnowledgeDoc, doc_id)
    if doc is None:
        raise NotFoundError(f"no knowledge entry '{doc_id}'")
    if doc.source not in ("captured", "promoted"):
        raise GuardFailedError(
            f"this entry comes from {doc.source} files: edit the file, then re-index"
        )
    doc.title, doc.body, doc.edited_by = title.strip()[:300], body, actor
    return save(session, doc)


# --- promotion ----------------------------------------------------------------------


def request_promotion(session: Session, doc_id: str, *, actor: str) -> Approval:
    doc = session.get(KnowledgeDoc, doc_id)
    if doc is None:
        raise NotFoundError(f"no knowledge entry '{doc_id}'")
    if doc.scope == GLOBAL or doc.project_id is None:
        raise GuardFailedError("this entry is already global")
    pending = session.scalar(
        select(Approval)
        .where(
            Approval.kind == ApprovalKind.KNOWLEDGE_PROMOTE,
            Approval.status == ApprovalStatus.PENDING,
            Approval.project_id == doc.project_id,
        )
        .where(Approval.payload["doc_id"].as_string() == doc.id)
    )
    if pending is not None:
        return pending
    approval = Approval(
        project_id=doc.project_id,
        kind=ApprovalKind.KNOWLEDGE_PROMOTE,
        requested_by=actor,
        payload={"doc_id": doc.id, "title": doc.title, "sha": doc.sha},
    )
    session.add(approval)
    session.flush()
    record_event(
        session,
        "approval.requested",
        {"approval_id": approval.id, "kind": approval.kind.value, "doc_id": doc.id},
        project_id=doc.project_id,
    )
    return approval


def apply_promotion(session: Session, approval: Approval) -> KnowledgeDoc:
    """Copy the approved entry, exactly as reviewed, to the global scope."""
    doc = session.get(KnowledgeDoc, str(approval.payload.get("doc_id")))
    if doc is None:
        raise NotFoundError("the entry to promote no longer exists")
    if doc.sha != approval.payload.get("sha"):
        raise GuardFailedError("the entry changed after the request; request promotion again")
    promoted = save(
        session,
        KnowledgeDoc(
            scope=GLOBAL,
            kind=doc.kind,
            source="promoted",
            path=f"promoted/{doc.id}.md",
            title=doc.title,
            body=doc.body,
            promoted_from=doc.id,
            edited_by=approval.decided_by,
        ),
    )
    record_event(
        session,
        "knowledge.promoted",
        {"doc_id": doc.id, "global_id": promoted.id, "approval_id": approval.id},
        project_id=approval.project_id,
    )
    return promoted
