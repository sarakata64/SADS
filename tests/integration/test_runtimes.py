"""Agent runtimes against test doubles: the built-in loop and the Claude Code CLI."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from sads.providers.config import ModelSpec, Pricing, ProvidersFile, ProviderSpec
from sads.providers.registry import ProviderRegistry
from sads.providers.runtimes.base import AgentRunRequest
from sads.providers.runtimes.claude_code import ClaudeCodeRuntime
from sads.providers.runtimes.sads_agent import SadsAgentRuntime
from sads.security.policy import RunPolicy
from tests.conftest import make_git_repo
from tests.helpers.cli_doubles import install_fake_claude
from tests.helpers.fake_llm import ScriptedLLM, fake_provider_file


def request(
    tmp_path: Path, workspace: Path, *, tools: list[str] | None = None, **kw: Any
) -> AgentRunRequest:
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    policy = RunPolicy(
        run_id="run1",
        project_id="p1",
        role="backend-engineer",
        workspace=str(workspace),
        tools=tools or ["read", "write", "shell"],
        write_globs=["src/**", "tests/**"],
        audit_log=str(run_dir / "audit.jsonl"),
    )
    policy.save(run_dir / "policy.json")
    return AgentRunRequest(
        run_id="run1",
        provider_id="fake",
        model="m1",
        workspace=workspace,
        system_prompt="You are a backend engineer.",
        task_prompt="Add a feature.",
        policy=policy,
        policy_path=run_dir / "policy.json",
        transcript_path=tmp_path / "transcripts" / "run1.jsonl",
        timeout_s=120,
        **kw,
    )


def audit_lines(req: AgentRunRequest) -> list[dict[str, Any]]:
    path = Path(req.policy.audit_log or "")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# --- sads_agent ------------------------------------------------------------------------


async def test_sads_agent_edits_runs_and_finishes(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo", {"src/app.py": "VALUE = 1\n"})
    llm = ScriptedLLM(
        [
            ("tools", [("read_file", {"path": "src/app.py"})]),
            (
                "tools",
                [
                    ("edit_file", {"path": "src/app.py", "old_text": "1", "new_text": "2"}),
                    ("write_file", {"path": ".sads/project.yaml", "content": "x"}),
                    ("run_command", {"argv": ["git", "push"]}),
                    ("run_command", {"argv": [sys.executable, "-c", "print('tests ok')"]}),
                ],
            ),
            ("tools", [("finish", {"summary": "VALUE is now 2; checked with a command."})]),
        ]
    )
    registry = ProviderRegistry(fake_provider_file(), transport=llm.transport)
    runtime = registry.runtime("fake", "m1")
    assert isinstance(runtime, SadsAgentRuntime)
    events: list[dict[str, Any]] = []
    req = request(tmp_path, repo, on_event=events.append)
    result = await runtime.run(req)

    assert result.ok and result.summary.startswith("VALUE is now 2")
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "VALUE = 2\n"
    assert not (repo / ".sads").exists()
    assert result.turns == 3 and result.usage.input_tokens == 300
    assert len(result.denials) == 2
    decisions = [(r["tool"], r["decision"]) for r in audit_lines(req)]
    assert decisions == [
        ("read_file", "allow"),
        ("edit_file", "allow"),
        ("write_file", "deny"),
        ("run_command", "deny"),
        ("run_command", "allow"),
        ("finish", "allow"),
    ]
    # The model saw the denial and the command output.
    tool_messages = [m for m in llm.requests[2]["messages"] if m["role"] == "tool"]
    assert any(m["content"].startswith("DENIED by SADS policy") for m in tool_messages)
    assert any("tests ok" in m["content"] for m in tool_messages)
    assert {e["kind"] for e in events} == {"tool"}
    # Only tools allowed for the role were offered.
    offered = {t["function"]["name"] for t in llm.requests[0]["tools"]}
    assert offered == {
        "read_file",
        "list_dir",
        "search",
        "write_file",
        "edit_file",
        "run_command",
        "finish",
    }


async def test_sads_agent_read_only_role_gets_read_tools_only(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo")
    llm = ScriptedLLM(
        [
            ("tools", [("write_file", {"path": "src/x.py", "content": "x"})]),
            ("text", "Analysis: fine."),
        ]
    )
    runtime = ProviderRegistry(fake_provider_file(), transport=llm.transport).runtime("fake", "m1")
    result = await runtime.run(request(tmp_path, repo, tools=["read"]))
    assert result.ok and result.summary == "Analysis: fine."
    assert not (repo / "src" / "x.py").exists()
    assert {t["function"]["name"] for t in llm.requests[0]["tools"]} == {
        "read_file",
        "list_dir",
        "search",
        "finish",
    }


async def test_sads_agent_transient_error_and_budget(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo")
    llm = ScriptedLLM([], status=429)
    runtime = ProviderRegistry(fake_provider_file(), transport=llm.transport).runtime("fake", "m1")
    result = await runtime.run(request(tmp_path, repo))
    assert not result.ok and result.transient and "rate_limit" in result.error

    priced = fake_provider_file()
    priced.providers["fake"].models["m1"].pricing = Pricing(
        input_per_mtok=1000.0, output_per_mtok=1000.0
    )
    llm = ScriptedLLM([("tools", [("list_dir", {"path": "."})])] * 3)
    runtime = ProviderRegistry(priced, transport=llm.transport).runtime("fake", "m1")
    result = await runtime.run(request(tmp_path / "b", repo, budget_usd=0.05))
    assert not result.ok and "budget" in result.error and result.cost_usd > 0.05


async def test_sads_agent_resumes_from_transcript(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo")
    first = ScriptedLLM([("tools", [("list_dir", {"path": "."})])])  # then the server fails
    runtime = ProviderRegistry(fake_provider_file(), transport=first.transport).runtime(
        "fake", "m1"
    )
    req = request(tmp_path, repo)
    interrupted = await runtime.run(req)
    assert not interrupted.ok

    second = ScriptedLLM([("tools", [("finish", {"summary": "done after resume"})])])
    runtime = ProviderRegistry(fake_provider_file(), transport=second.transport).runtime(
        "fake", "m1"
    )
    req.resume = True
    result = await runtime.run(req)
    assert result.ok and result.summary == "done after resume"
    roles = [m["role"] for m in second.requests[0]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "user"]
    assert "interrupted" in second.requests[0]["messages"][-1]["content"]


# --- claude_code -----------------------------------------------------------------------


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProviderSpec:
    launcher = install_fake_claude(tmp_path / "bin")
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "argv.json"))
    return ProviderSpec(
        type="claude_code",
        command=str(launcher),
        inherit_env=["FAKE_CLAUDE_RECORD", "FAKE_CLAUDE_SCENARIO", "FAKE_CLAUDE_PLAN"],
        models={"haiku": ModelSpec()},
    )


async def test_claude_code_runtime_with_real_hook(
    tmp_path: Path, fake_claude: ProviderSpec
) -> None:
    repo = make_git_repo(tmp_path / "repo")
    req = request(tmp_path, repo, session_id="11111111-2222-3333-4444-555555555555", budget_usd=1.5)
    req.model = "haiku"
    events: list[dict[str, Any]] = []
    req.on_event = events.append
    result = await ClaudeCodeRuntime(fake_claude).run(req)

    assert result.ok, result.error
    assert result.summary == "Added src/feature.py."
    assert result.cost_usd == pytest.approx(0.0123)
    assert result.usage.input_tokens == 115 and result.usage.output_tokens == 42
    assert result.session_id == "11111111-2222-3333-4444-555555555555"
    assert (repo / "src" / "feature.py").is_file()
    assert not (repo / ".sads").exists()
    assert len(result.denials) == 2

    recorded = json.loads((tmp_path / "argv.json").read_text(encoding="utf-8"))
    argv = recorded["argv"]
    assert recorded["stdin"] == "Add a feature."
    assert argv[argv.index("--permission-mode") + 1] == "default"
    assert "bypassPermissions" not in argv and "--dangerously-skip-permissions" not in argv
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in argv
    assert (
        argv[argv.index("--tools") + 1]
        == "TodoWrite,Read,Glob,Grep,Write,Edit,MultiEdit,NotebookEdit,Bash"
    )
    assert argv[argv.index("--max-budget-usd") + 1] == "1.50"
    assert argv[argv.index("--session-id") + 1] == req.session_id
    system_prompt = Path(argv[argv.index("--append-system-prompt-file") + 1])
    assert system_prompt.read_text(encoding="utf-8") == "You are a backend engineer."

    decisions = [(r["tool"], r["decision"]) for r in audit_lines(req)]
    assert decisions == [("Write", "allow"), ("Write", "deny"), ("Bash", "deny")]
    assert req.transcript_path.read_text(encoding="utf-8").count('"type": "result"') == 1
    assert {"session", "tool", "result"} <= {e["kind"] for e in events}


async def test_claude_code_resume_uses_resume_flag(
    tmp_path: Path, fake_claude: ProviderSpec
) -> None:
    repo = make_git_repo(tmp_path / "repo")
    req = request(tmp_path, repo, session_id="abc", resume=True)
    req.model = "haiku"
    await ClaudeCodeRuntime(fake_claude).run(req)
    recorded = json.loads((tmp_path / "argv.json").read_text(encoding="utf-8"))
    assert recorded["argv"][recorded["argv"].index("--resume") + 1] == "abc"
    assert "--session-id" not in recorded["argv"]
    assert "interrupted" in recorded["stdin"]


async def test_claude_code_rate_limit_is_transient(
    tmp_path: Path, fake_claude: ProviderSpec, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_SCENARIO", "ratelimit")
    repo = make_git_repo(tmp_path / "repo")
    req = request(tmp_path, repo)
    req.model = "haiku"
    result = await ClaudeCodeRuntime(fake_claude).run(req)
    assert not result.ok and result.transient and "rate limit" in result.error
    assert result.exit_code == 1


async def test_claude_code_error_result(
    tmp_path: Path, fake_claude: ProviderSpec, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_SCENARIO", "error_result")
    repo = make_git_repo(tmp_path / "repo")
    req = request(tmp_path, repo)
    req.model = "haiku"
    result = await ClaudeCodeRuntime(fake_claude).run(req)
    assert not result.ok and not result.transient
    assert result.error.startswith("error_max_turns")


async def test_cli_probe(fake_claude: ProviderSpec) -> None:
    from sads.providers.config import ProvidersFile

    probe = await ProviderRegistry(ProvidersFile(providers={"c": fake_claude})).probe("c", "haiku")
    assert probe.ok and "Claude Code fake" in probe.checks["version"]


# --- external_cli ----------------------------------------------------------------------

EXTERNAL_AGENT = """
import pathlib, sys
prompt = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
assert "Add a feature." in prompt and "backend engineer" in prompt
pathlib.Path("src").mkdir(exist_ok=True)
pathlib.Path("src/ext.py").write_text("E = 1\\n", encoding="utf-8")
print("model", sys.argv[2])
print("changed src/ext.py")
sys.exit(int(sys.argv[3]))
"""


@pytest.mark.parametrize("exit_code", [0, 4])
async def test_external_cli_runtime(tmp_path: Path, exit_code: int) -> None:
    from sads.providers.runtimes.external_cli import ExternalCliRuntime

    agent = tmp_path / "agent.py"
    agent.write_text(EXTERNAL_AGENT, encoding="utf-8")
    spec = ProviderSpec(
        type="external_cli",
        command_template=[sys.executable, str(agent), "{prompt_file}", "{model}", str(exit_code)],
        models={"default": ModelSpec()},
    )
    repo = make_git_repo(tmp_path / "repo")
    req = request(tmp_path, repo)
    req.model = "default"
    runtime = ProviderRegistry(ProvidersFile(providers={"x": spec})).runtime("x", "default")
    assert isinstance(runtime, ExternalCliRuntime) and runtime.reduced_control
    result = await runtime.run(req)
    assert (repo / "src" / "ext.py").is_file()
    assert "changed src/ext.py" in result.summary and "model default" in result.summary
    assert result.ok is (exit_code == 0)
    if exit_code:
        assert result.error.startswith("exit code 4")
    assert "changed src/ext.py" in req.transcript_path.read_text(encoding="utf-8")
