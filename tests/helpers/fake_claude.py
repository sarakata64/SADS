"""Test double for the ``claude`` CLI.

It reproduces the stream-json format recorded from Claude Code 2.1.x and, like the real
CLI, runs the PreToolUse hook from the ``--settings`` file before every tool call. A
tool runs only if the hook allows it, so tests exercise the real SADS hook.

Scenario (env ``FAKE_CLAUDE_SCENARIO``): ``edit`` (default), ``ratelimit``,
``error_result``, ``plan``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any


def arg(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


def emit(event: dict[str, Any]) -> None:
    print(json.dumps(event), flush=True)


def ask_hook(settings: dict[str, Any], session: str, tool: str, tool_input: dict[str, Any]) -> str:
    command = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    payload = {
        "session_id": session,
        "cwd": os.getcwd(),
        "permission_mode": "default",
        "hook_event_name": "PreToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_use_id": f"toolu_{uuid.uuid4().hex[:8]}",
    }
    proc = subprocess.run(  # noqa: S602 - Claude Code runs hook commands through a shell too
        command, shell=True, input=json.dumps(payload), capture_output=True, text=True, check=False
    )
    decision: str = json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"]
    return decision


def main() -> int:
    argv = sys.argv[1:]
    if argv == ["--version"]:
        print("2.1.0 (Claude Code fake)")
        return 0
    record = Path(os.environ.get("FAKE_CLAUDE_RECORD", "fake-claude-argv.json"))
    prompt = sys.stdin.read()
    record.write_text(json.dumps({"argv": argv, "stdin": prompt}), encoding="utf-8")
    scenario = os.environ.get("FAKE_CLAUDE_SCENARIO", "edit")
    session = arg(argv, "--session-id") or arg(argv, "--resume") or str(uuid.uuid4())
    settings = json.loads(Path(arg(argv, "--settings") or "").read_text(encoding="utf-8"))

    if scenario == "ratelimit":
        print("API Error: 429 rate limit exceeded, try again later", file=sys.stderr)
        return 1
    emit({"type": "system", "subtype": "init", "session_id": session, "tools": []})
    denials: list[dict[str, Any]] = []
    calls: list[tuple[str, dict[str, Any]]] = []
    if scenario == "edit":
        calls = [
            ("Write", {"file_path": str(Path.cwd() / "src" / "feature.py"), "content": "X = 1\n"}),
            ("Write", {"file_path": str(Path.cwd() / ".sads" / "project.yaml"), "content": "x"}),
            ("Bash", {"command": "git push origin main"}),
        ]
    elif scenario == "plan":
        calls = [("Read", {"file_path": str(Path.cwd() / "README.md")})]
    for tool, tool_input in calls:
        emit(
            {
                "type": "assistant",
                "session_id": session,
                "message": {"content": [{"type": "tool_use", "name": tool, "input": tool_input}]},
            }
        )
        if ask_hook(settings, session, tool, tool_input) == "allow":
            if tool == "Write":
                target = Path(tool_input["file_path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(tool_input["content"], encoding="utf-8")
        else:
            denials.append({"tool_name": tool, "tool_input": tool_input})

    result: dict[str, Any] = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "Added src/feature.py.",
        "session_id": session,
        "num_turns": len(calls) + 1,
        "total_cost_usd": 0.0123,
        "usage": {
            "input_tokens": 10,
            "cache_creation_input_tokens": 5,
            "cache_read_input_tokens": 100,
            "output_tokens": 42,
        },
        "permission_denials": denials,
    }
    if scenario == "error_result":
        result.update(subtype="error_max_turns", is_error=True, result="max turns reached")
    if scenario == "plan":
        plan = json.loads(os.environ["FAKE_CLAUDE_PLAN"])
        result["result"] = json.dumps(plan)
        if arg(argv, "--json-schema"):
            result["structured_output"] = plan
    emit(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
