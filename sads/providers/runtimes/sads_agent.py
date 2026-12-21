"""Built-in agent loop: turns any tool-calling completion model into a coding agent.

This runtime is what makes SADS usable without Claude Code. The model proposes tool
calls; SADS checks each one against the policy, executes it itself inside the
workspace, audits it, and returns the result. The model never touches the machine.
"""

from __future__ import annotations

import json
from typing import Any

from sads.execution.tools import WorkspaceTools
from sads.providers.adapters.base import CompletionAdapter
from sads.providers.config import ProviderSpec
from sads.providers.runtimes.base import AgentRunRequest, AgentRunResult, emit
from sads.providers.types import ChatMessage, ProviderError, Usage
from sads.security.policy import PolicyEngine, decision_record

AGENT_INSTRUCTIONS = """
You work inside a git worktree prepared for this task. Use only the tools provided.
Paths are relative to the workspace root. Commands run without a shell: give argv lists.
Some actions are refused by policy; when a tool result starts with DENIED, do not try
to work around it. Verify your work (build, tests) when you can, then call `finish`
with a short summary of what you changed and how you verified it.
""".strip()


class SadsAgentRuntime:
    def __init__(self, adapter: CompletionAdapter, spec: ProviderSpec) -> None:
        self.adapter = adapter
        self.spec = spec

    async def run(self, request: AgentRunRequest) -> AgentRunResult:
        engine = PolicyEngine(request.policy)
        tools = WorkspaceTools(request.workspace, inherit_env=self.spec.inherit_env)
        specs = tools.specs_for(request.policy.tools)
        messages = self._initial_messages(request)
        usage = Usage()
        cost = 0.0
        denials: list[str] = []
        summary = ""
        request.transcript_path.parent.mkdir(parents=True, exist_ok=True)

        with request.transcript_path.open("a", encoding="utf-8") as transcript:

            def log(entry: dict[str, Any]) -> None:
                transcript.write(json.dumps(entry, ensure_ascii=False) + "\n")
                transcript.flush()

            if messages[-1].content == request.task_prompt:  # fresh start (not a resume)
                log({"type": "task", "prompt": request.task_prompt})

            for turn in range(1, request.max_turns + 1):
                try:
                    result = await self.adapter.complete(request.model, messages, tools=specs)
                except ProviderError as exc:
                    log({"type": "error", "error": str(exc)})
                    return AgentRunResult(
                        ok=False,
                        summary=summary,
                        usage=usage,
                        cost_usd=cost,
                        error=str(exc),
                        transient=exc.pause is not None,
                        pause=exc.pause,
                        denials=denials,
                        turns=turn - 1,
                    )
                usage.add(result.usage)
                cost += self._cost(request.model, result.usage)
                messages.append(ChatMessage("assistant", result.text, tool_calls=result.tool_calls))
                log(
                    {
                        "type": "assistant",
                        "turn": turn,
                        "text": result.text,
                        "tool_calls": [
                            {"id": c.id, "name": c.name, "arguments": c.arguments}
                            for c in result.tool_calls
                        ],
                    }
                )
                if result.text:
                    emit(request, {"kind": "text", "text": result.text[:2000]})

                if request.budget_usd is not None and cost > request.budget_usd:
                    return AgentRunResult(
                        ok=False,
                        summary=summary,
                        usage=usage,
                        cost_usd=cost,
                        error=f"budget of ${request.budget_usd:.2f} exceeded",
                        denials=denials,
                        turns=turn,
                    )
                if not result.tool_calls:
                    # A model that answers without calling `finish` is taken at its word once.
                    return AgentRunResult(
                        ok=True,
                        summary=result.text,
                        usage=usage,
                        cost_usd=cost,
                        denials=denials,
                        turns=turn,
                    )

                for call in result.tool_calls:
                    decision = engine.evaluate_sads(call.name, call.arguments)
                    if request.policy.audit_log:
                        with open(request.policy.audit_log, "a", encoding="utf-8") as audit:
                            audit.write(decision_record(request.policy, call.name, decision) + "\n")
                    emit(
                        request,
                        {
                            "kind": "tool",
                            "tool": call.name,
                            "decision": decision.verdict.value,
                            "target": decision.target[:300],
                        },
                    )
                    if call.name == "finish" and decision.allowed:
                        summary = str(call.arguments.get("summary", ""))
                        log({"type": "finish", "summary": summary})
                        return AgentRunResult(
                            ok=True,
                            summary=summary,
                            usage=usage,
                            cost_usd=cost,
                            denials=denials,
                            turns=turn,
                        )
                    if not decision.allowed:
                        denials.append(f"{call.name}: {decision.reason}")
                        output = f"DENIED by SADS policy: {decision.reason}"
                    else:
                        try:
                            output = await tools.execute(call.name, call.arguments)
                        except Exception as exc:  # report tool errors to the model
                            output = f"ERROR: {type(exc).__name__}: {exc}"
                    log(
                        {
                            "type": "tool_result",
                            "id": call.id,
                            "name": call.name,
                            "output": output[:4000],
                        }
                    )
                    messages.append(
                        ChatMessage("tool", output, tool_call_id=call.id, tool_name=call.name)
                    )

        return AgentRunResult(
            ok=False,
            summary=summary,
            usage=usage,
            cost_usd=cost,
            error=f"stopped after {request.max_turns} turns without finishing",
            denials=denials,
            turns=request.max_turns,
        )

    def _initial_messages(self, request: AgentRunRequest) -> list[ChatMessage]:
        if request.resume and request.transcript_path.is_file():
            restored = _restore(request.transcript_path)
            if restored:
                return [
                    ChatMessage("system", f"{request.system_prompt}\n\n{AGENT_INSTRUCTIONS}"),
                    *restored,
                    ChatMessage("user", "The previous session was interrupted. Continue the task."),
                ]
        return [
            ChatMessage("system", f"{request.system_prompt}\n\n{AGENT_INSTRUCTIONS}"),
            ChatMessage("user", request.task_prompt),
        ]

    def _cost(self, model: str, usage: Usage) -> float:
        pricing = self.spec.models[model].pricing
        if pricing is None:
            return 0.0
        return (
            usage.input_tokens * pricing.input_per_mtok
            + usage.output_tokens * pricing.output_per_mtok
        ) / 1e6


def _restore(path: Any) -> list[ChatMessage]:
    """Rebuild the conversation from a transcript (used to resume after a crash)."""
    from sads.providers.types import ToolCall

    messages: list[ChatMessage] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("type") == "task":
            messages.append(ChatMessage("user", entry["prompt"]))
        elif entry.get("type") == "assistant":
            calls = [
                ToolCall(c["id"], c["name"], c["arguments"]) for c in entry.get("tool_calls", [])
            ]
            messages.append(ChatMessage("assistant", entry.get("text", ""), tool_calls=calls))
        elif entry.get("type") == "tool_result":
            messages.append(
                ChatMessage(
                    "tool", entry["output"], tool_call_id=entry["id"], tool_name=entry["name"]
                )
            )
    # A dangling assistant turn with unanswered tool calls cannot be replayed.
    while messages and messages[-1].role == "assistant" and messages[-1].tool_calls:
        messages.pop()
    return messages
