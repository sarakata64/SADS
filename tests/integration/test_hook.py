"""The PreToolUse hook as Claude Code runs it: a separate process, JSON on stdin."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from sads.security.policy import RunPolicy


def run_hook(policy_path: Path, payload: dict[str, Any] | str) -> dict[str, Any]:
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    proc = subprocess.run(
        [sys.executable, "-m", "sads.security.hook", str(policy_path)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out: dict[str, Any] = json.loads(proc.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    return out


def make_policy(tmp_path: Path) -> tuple[Path, Path, Path]:
    ws = tmp_path / "ws"
    ws.mkdir()
    audit = tmp_path / "audit.jsonl"
    policy = RunPolicy(
        run_id="run1",
        project_id="p1",
        role="qa-engineer",
        workspace=str(ws),
        tools=["read", "write", "shell"],
        write_globs=["tests/**"],
        audit_log=str(audit),
    )
    path = tmp_path / "policy.json"
    policy.save(path)
    return path, ws, audit


def test_hook_allows_denies_and_audits(tmp_path: Path) -> None:
    policy_path, ws, audit = make_policy(tmp_path)
    allowed = run_hook(
        policy_path,
        {"tool_name": "Write", "tool_input": {"file_path": str(ws / "tests" / "t.py")}},
    )
    assert allowed["permissionDecision"] == "allow"
    out_of_scope = run_hook(
        policy_path, {"tool_name": "Edit", "tool_input": {"file_path": str(ws / "src" / "a.py")}}
    )
    assert out_of_scope["permissionDecision"] == "deny"
    assert "write scope" in out_of_scope["permissionDecisionReason"]
    push = run_hook(policy_path, {"tool_name": "Bash", "tool_input": {"command": "git push"}})
    assert push["permissionDecision"] == "deny"

    records = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert [r["decision"] for r in records] == ["allow", "deny", "deny"]
    assert records[2]["needs_approval"] is False and records[2]["run_id"] == "run1"


def test_hook_honours_the_cli_scratch_directory(tmp_path: Path) -> None:
    policy_path, _ws, _ = make_policy(tmp_path)
    scratch = tmp_path / "scratch"
    out = run_hook(
        policy_path,
        {
            "tool_name": "Write",
            "tool_input": {"file_path": str(scratch / "notes.md")},
            "scratchpad_dir": str(scratch),
        },
    )
    assert out["permissionDecision"] == "allow"


def test_hook_fails_closed(tmp_path: Path) -> None:
    policy_path, _, _ = make_policy(tmp_path)
    assert run_hook(policy_path, "{not json")["permissionDecision"] == "deny"
    missing = run_hook(tmp_path / "nope.json", {"tool_name": "Read", "tool_input": {}})
    assert missing["permissionDecision"] == "deny"
    assert "policy unavailable" in missing["permissionDecisionReason"]
