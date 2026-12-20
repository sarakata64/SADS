"""Claude Code PreToolUse hook: ``python -m sads.security.hook <policy.json>``.

Claude Code sends the tool call as JSON on stdin. The hook answers with a
``permissionDecision`` and appends every decision to the run's audit log. Any internal
error results in **deny**: failing open would defeat the purpose.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from sads.security.policy import Decision, PolicyEngine, RunPolicy, Verdict, decision_record


def decide(policy: RunPolicy, payload: dict[str, Any]) -> Decision:
    engine = PolicyEngine(policy)
    scratch = payload.get("scratchpad_dir")
    if isinstance(scratch, str) and scratch:
        engine.extra_dirs.append(Path(scratch).resolve())
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    return engine.evaluate_claude(tool, tool_input, cwd=payload.get("cwd"))


def respond(decision: Decision) -> str:
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision.verdict.value,
                "permissionDecisionReason": f"SADS policy: {decision.reason}",
            }
        }
    )


def main(argv: list[str]) -> int:
    try:
        policy = RunPolicy.load(Path(argv[1]))
    except Exception as exc:
        print(respond(Decision(Verdict.DENY, f"policy unavailable ({exc})", "error")))
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        decision = decide(policy, payload)
        tool = str(payload.get("tool_name", ""))
    except Exception as exc:
        decision = Decision(Verdict.DENY, f"hook error ({type(exc).__name__}: {exc})", "error")
        tool = "?"
    if policy.audit_log:
        try:
            with open(policy.audit_log, "a", encoding="utf-8") as log:
                log.write(decision_record(policy, tool, decision) + "\n")
        except OSError:
            decision = Decision(Verdict.DENY, "audit log not writable", "error")
    print(respond(decision))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
