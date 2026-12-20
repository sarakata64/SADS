from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import AuditDecision
from sads.db.models import AuditEvent
from sads.db.session import write_session
from sads.security.audit import GENESIS, append_audit, ingest_hook_log, verify_chain


def test_chain_verifies_and_detects_tampering(session_factory: sessionmaker[Session]) -> None:
    with write_session(session_factory) as s:
        first = append_audit(s, actor="human:me", action="approve", decision=AuditDecision.ALLOW)
        for i in range(4):
            append_audit(
                s, actor="agent:x", action=f"tool:{i}", decision=AuditDecision.DENY, reason="r"
            )
        s.commit()
        assert first.prev_hash == GENESIS
    with session_factory() as s:
        report = verify_chain(s)
        assert report.ok and report.checked == 5

    with write_session(session_factory) as s:
        s.execute(update(AuditEvent).where(AuditEvent.seq == 3).values(reason="edited"))
        s.commit()
    with session_factory() as s:
        report = verify_chain(s)
        assert not report.ok and report.first_broken_seq == 3 and report.checked == 2


def test_deleting_a_row_breaks_the_chain(session_factory: sessionmaker[Session]) -> None:
    with write_session(session_factory) as s:
        for i in range(3):
            append_audit(s, actor="a", action=str(i), decision=AuditDecision.ALLOW)
        s.commit()
    with write_session(session_factory) as s:
        s.delete(s.get_one(AuditEvent, 2))
        s.commit()
    with session_factory() as s:
        assert verify_chain(s).first_broken_seq == 3


def test_ingest_hook_log(session_factory: sessionmaker[Session], tmp_path: Path) -> None:
    log = tmp_path / "audit.jsonl"
    log.write_text(
        json.dumps({"tool": "Bash", "decision": "deny", "target": "git push", "run_id": "r1"})
        + "\n\nnot json\n"
        + json.dumps({"tool": "Read", "decision": "allow", "target": "a.py"})
        + "\n",
        encoding="utf-8",
    )
    with write_session(session_factory) as s:
        records = ingest_hook_log(s, log, actor="agent:qa")
        s.commit()
    assert [r["decision"] for r in records] == ["deny", "deny", "allow"]
    with session_factory() as s:
        assert verify_chain(s).checked == 3
        rows = s.query(AuditEvent).order_by(AuditEvent.seq).all()
        assert rows[0].action == "tool:Bash" and rows[0].run_id == "r1"
        assert rows[1].reason == "unparseable hook record"
    with write_session(session_factory) as s:
        assert ingest_hook_log(s, tmp_path / "missing.jsonl", actor="x") == []
