"""Generic runtime for other agentic CLIs (Codex CLI, Gemini CLI, Copilot CLI, Aider...).

SADS cannot intercept these tools' actions before they happen, so control is reduced:
* the CLI runs only inside the task worktree, with a scrubbed environment;
* after the run, the dispatcher rejects any change outside the role's write scope;
* gates and independent review still apply.
Such runs are flagged ``reduced_control`` on their ``run.started`` event.
"""

from __future__ import annotations

from sads.execution.process import build_env, run_process
from sads.providers.availability import classify
from sads.providers.config import ProviderSpec
from sads.providers.runtimes.base import AgentRunRequest, AgentRunResult, emit


class ExternalCliRuntime:
    reduced_control = True

    def __init__(self, spec: ProviderSpec) -> None:
        self.spec = spec

    def build_argv(self, request: AgentRunRequest) -> list[str]:
        prompt_file = request.policy_path.parent / "prompt.md"
        prompt_file.write_text(
            f"{request.system_prompt}\n\n---\n\n{request.task_prompt}", encoding="utf-8"
        )
        values = {
            "{prompt}": f"{request.system_prompt}\n\n---\n\n{request.task_prompt}",
            "{prompt_file}": str(prompt_file),
            "{model}": request.model,
            "{workspace}": str(request.workspace),
        }
        argv: list[str] = []
        for arg in self.spec.command_template or []:
            for key, value in values.items():
                arg = arg.replace(key, value)
            argv.append(arg)
        return argv + list(self.spec.extra_args)

    async def run(self, request: AgentRunRequest) -> AgentRunResult:
        request.transcript_path.parent.mkdir(parents=True, exist_ok=True)
        lines: list[str] = []

        def on_line(line: str) -> None:
            lines.append(line)
            emit(request, {"kind": "text", "text": line[:2000]})

        proc = await run_process(
            self.build_argv(request),
            cwd=request.workspace,
            env=build_env(inherit=self.spec.inherit_env),
            timeout_s=request.timeout_s,
            idle_timeout_s=request.idle_timeout_s,
            on_stdout_line=on_line,
            on_start=request.on_start,
        )
        request.transcript_path.write_text(
            proc.stdout + "\n--- stderr ---\n" + proc.stderr, encoding="utf-8"
        )
        ok = proc.ok
        error = ""
        pause = None
        if not ok:
            error = (
                "timed out"
                if proc.timed_out
                else f"exit code {proc.returncode}: {proc.stderr[-2000:]}"
            )
            if not proc.timed_out:
                pause = classify(f"{proc.stderr[-4000:]}\n{proc.stdout[-2000:]}")
        return AgentRunResult(
            ok=ok,
            summary="\n".join(lines[-40:]),
            exit_code=proc.returncode,
            error=error,
            transient=pause is not None,
            pause=pause,
            cost_is_estimate=True,
        )
