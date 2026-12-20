"""Append-only, hash-chained audit log.

Each row stores ``hash = sha256(prev_hash || canonical(row))``. Changing, deleting or
reordering any row breaks the chain, and ``verify_chain`` reports the first broken
sequence number.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import AuditDecision
from sads.db.models import AuditEvent
from sads.db.types import utcnow

GENESIS = "0" * 64


def _canonical(
    ts: datetime,
    project_id: str | None,
    run_id: str | None,
    actor: str,
    action: str,
    target: str,
    decision: str,
    reason: str,
) -> str:
    return json.dumps(
        [ts.isoformat(), project_id, run_id, actor, action, target, decision, reason],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _digest(prev_hash: str, canonical: str) -> str:
    return hashlib.sha256(f"{prev_hash}|{canonical}".encode()).hexdigest()


def append_audit(
    session: Session,
    *,
    actor: str,
    action: str,
    decision: AuditDecision,
    target: str = "",
    reason: str = "",
    project_id: str | None = None,
    run_id: str | None = None,
) -> AuditEvent:
    """Append one event. Call inside a ``write_session`` so the chain cannot fork."""
    last = session.scalar(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1))
    prev = last.hash if last else GENESIS
    ts = utcnow()
    target = target[:4000]
    reason = reason[:4000]
    row = AuditEvent(
        ts=ts,
        project_id=project_id,
        run_id=run_id,
        actor=actor,
        action=action,
        target=target,
        decision=decision,
        reason=reason,
        prev_hash=prev,
        hash=_digest(
            prev, _canonical(ts, project_id, run_id, actor, action, target, decision.value, reason)
        ),
    )
    session.add(row)
    session.flush()
    return row


@dataclass
class ChainReport:
    ok: bool
    checked: int
    first_broken_seq: int | None = None
    detail: str = ""


def verify_chain(session: Session) -> ChainReport:
    prev = GENESIS
    checked = 0
    for row in session.scalars(select(AuditEvent).order_by(AuditEvent.seq)):
        expected = _digest(
            prev,
            _canonical(
                row.ts,
                row.project_id,
                row.run_id,
                row.actor,
                row.action,
                row.target,
                row.decision.value,
                row.reason,
            ),
        )
        if row.prev_hash != prev or row.hash != expected:
            return ChainReport(
                False, checked, row.seq, "row content or order does not match the chain"
            )
        prev = row.hash
        checked += 1
    return ChainReport(True, checked)


def ingest_hook_log(session: Session, path: Path, *, actor: str) -> list[dict[str, object]]:
    """Move the hook's JSONL decisions for one run into the chained audit table."""
    records: list[dict[str, object]] = []
    if not path.is_file():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            rec = {
                "tool": "?",
                "decision": "deny",
                "reason": "unparseable hook record",
                "target": line[:500],
            }
        records.append(rec)
        append_audit(
            session,
            actor=actor,
            action=f"tool:{rec.get('tool', '?')}",
            decision=AuditDecision(str(rec.get("decision", "deny"))),
            target=str(rec.get("target", "")),
            reason=str(rec.get("reason", "")),
            project_id=str(rec["project_id"]) if rec.get("project_id") else None,
            run_id=str(rec["run_id"]) if rec.get("run_id") else None,
        )
    return records
