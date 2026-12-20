"""Claude Code CLI runtime (headless ``claude -p``).

Verified against Claude Code 2.1.x:
* ``--output-format stream-json --verbose`` emits one JSON object per line. The final
  ``{"type":"result"}`` carries ``session_id``, ``total_cost_usd``, ``usage``,
  ``is_error`` and ``permission_denials``.
* A PreToolUse hook receives the call on stdin and answers with
  ``hookSpecificOutput.permissionDecision``. ``deny`` blocks the tool and ``allow``
  grants it in non-interactive mode.
* With ``--json-schema``, the result message carries the validated object under
  ``structured_output`` (and its JSON text under ``result``).
* ``--setting-sources ""`` and ``--strict-mcp-config`` keep the user's personal
  settings, hooks and MCP servers, and the repository's own ``.claude/`` settings, out
  of SADS runs.
"""

from __future__ import annotations

import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any

from sads.execution.process import build_env, run_process
from sads.providers.config import ProviderSpec
from sads.providers.runtimes.base import AgentRunRequest, AgentRunResult, emit
from sads.providers.types import Usage

CATEGORY_TOOLS = {
    "read": ["Read", "Glob", "Grep"],
    "write": ["Write", "Edit", "MultiEdit", "NotebookEdit"],
    "shell": ["Bash"],
    "web": ["WebFetch", "WebSearch"],
}
TRANSIENT_PATTERNS = re.compile(
    r"rate.?limit|usage limit|overloaded|529|503|temporarily unavailable|quota|try again later",
    re.IGNORECASE,
)
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "NODE_EXTRA_CA_CERTS", "CLAUDE_CONFIG_DIR")


def hook_command(policy_path: Path) -> str:
    return f'"{sys.executable}" -m sads.security.hook "{policy_path}"'


def build_settings(policy_path: Path) -> dict[str, Any]:
    return {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [{"type": "command", "command": hook_command(policy_path)}],
                }
            ]
        },
    }


def tools_for(categories: list[str]) -> list[str]:
    names = ["TodoWrite"]
    for category in ("read", "write", "shell", "web"):
        if category in categories:
            names += CATEGORY_TOOLS[category]
    return names


class ClaudeCodeRuntime:
    def __init__(self, spec: ProviderSpec) -> None:
        self.spec = spec

    def build_argv(
        self, request: AgentRunRequest, settings_path: Path, system_prompt_path: Path
    ) -> list[str]:
        argv = [
            self.spec.command or "claude",
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            request.model,
            "--settings",
            str(settings_path),
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--permission-mode",
            "default",
            "--max-turns",
            str(request.max_turns),
            "--append-system-prompt-file",
            str(system_prompt_path),
            "--tools",
            ",".join(tools_for(request.policy.tools)),
        ]
        session_id = request.session_id or str(uuid.uuid4())
        argv += ["--resume", session_id] if request.resume else ["--session-id", session_id]
        if request.budget_usd is not None:
            argv += ["--max-budget-usd", f"{request.budget_usd:.2f}"]
        if request.json_schema is not None:
            argv += ["--json-schema", json.dumps(request.json_schema)]
        return argv + list(self.spec.extra_args)

    async def run(self, request: AgentRunRequest) -> AgentRunResult:
        run_dir = request.policy_path.parent
        settings_path = run_dir / "claude-settings.json"
        settings_path.write_text(
            json.dumps(build_settings(request.policy_path), indent=2), encoding="utf-8"
        )
        system_prompt_path = run_dir / "system-prompt.md"
        system_prompt_path.write_text(request.system_prompt, encoding="utf-8")
        request.policy.save(request.policy_path)
        request.transcript_path.parent.mkdir(parents=True, exist_ok=True)

        state: dict[str, Any] = {"result": None, "session_id": request.session_id, "turns": 0}
        transcript = request.transcript_path.open("a", encoding="utf-8")

        def on_line(line: str) -> None:
            if not line.strip():
                return
            transcript.write(line + "\n")
            transcript.flush()
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                return
            self._observe(request, event, state)

        prompt = (
            "The previous session was interrupted. Continue the task where you left off."
            if request.resume
            else request.task_prompt
        )
        try:
            proc = await run_process(
                self.build_argv(request, settings_path, system_prompt_path),
                cwd=request.workspace,
                env=build_env(inherit=[*PROXY_VARS, *self.spec.inherit_env]),
                timeout_s=request.timeout_s,
                idle_timeout_s=request.idle_timeout_s,
                on_stdout_line=on_line,
                on_start=request.on_start,
                stdin_text=prompt,
            )
        finally:
            transcript.close()

        result: dict[str, Any] | None = state["result"]
        if result is None:
            detail = proc.stderr.strip()[-2000:] or "no result message from claude"
            if proc.timed_out or proc.idle_timed_out:
                detail = (
                    "timed out" if proc.timed_out else "no output for too long"
                ) + f"; {detail}"
            return AgentRunResult(
                ok=False,
                summary="",
                session_id=state["session_id"],
                exit_code=proc.returncode,
                error=detail,
                transient=bool(TRANSIENT_PATTERNS.search(detail)) and not proc.timed_out,
                turns=state["turns"],
            )
        usage_raw = result.get("usage") or {}
        usage = Usage(
            input_tokens=int(usage_raw.get("input_tokens", 0))
            + int(usage_raw.get("cache_creation_input_tokens", 0))
            + int(usage_raw.get("cache_read_input_tokens", 0)),
            output_tokens=int(usage_raw.get("output_tokens", 0)),
        )
        is_error = bool(result.get("is_error")) or result.get("subtype") != "success"
        text = str(result.get("result") or "")
        denials = [
            f"{d.get('tool_name', '?')}: {json.dumps(d.get('tool_input', {}))[:200]}"
            for d in result.get("permission_denials") or []
            if isinstance(d, dict)
        ]
        error = "" if not is_error else f"{result.get('subtype')}: {text[:2000]}"
        return AgentRunResult(
            ok=proc.returncode == 0 and not is_error,
            summary=text,
            usage=usage,
            cost_usd=float(result.get("total_cost_usd") or 0.0),
            cost_is_estimate=True,
            session_id=str(result.get("session_id") or state["session_id"] or "") or None,
            exit_code=proc.returncode,
            error=error,
            transient=is_error and bool(TRANSIENT_PATTERNS.search(error)),
            denials=denials,
            turns=int(result.get("num_turns") or state["turns"]),
            structured=result.get("structured_output")
            if isinstance(result.get("structured_output"), dict)
            else None,
        )

    def _observe(
        self, request: AgentRunRequest, event: dict[str, Any], state: dict[str, Any]
    ) -> None:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            state["session_id"] = event.get("session_id") or state["session_id"]
            emit(request, {"kind": "session", "session_id": state["session_id"]})
        elif kind == "assistant":
            state["turns"] += 1
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") == "tool_use":
                    emit(
                        request,
                        {
                            "kind": "tool",
                            "tool": block.get("name"),
                            "input": json.dumps(block.get("input"))[:300],
                        },
                    )
                elif block.get("type") == "text" and block.get("text"):
                    emit(request, {"kind": "text", "text": str(block["text"])[:2000]})
        elif kind == "result":
            state["result"] = event
            emit(
                request,
                {
                    "kind": "result",
                    "subtype": event.get("subtype"),
                    "cost_usd": event.get("total_cost_usd"),
                },
            )
