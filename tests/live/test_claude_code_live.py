"""Live: the real Claude Code CLI under the SADS hook, on a throwaway repository.

Run with ``uv run pytest -m live``. Uses the locally logged-in Claude Code and the
cheapest model (a few cents).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from sads.providers.config import ModelSpec, ProviderSpec
from sads.providers.runtimes.base import AgentRunRequest
from sads.providers.runtimes.claude_code import ClaudeCodeRuntime
from sads.security.policy import RunPolicy
from tests.conftest import make_git_repo

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not installed"),
]


async def test_real_claude_code_edits_and_is_policed(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo", {"README.md": "# throwaway\n"})
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    policy = RunPolicy(
        run_id="live1",
        project_id="live",
        role="backend-engineer",
        workspace=str(repo),
        tools=["read", "write", "shell"],
        write_globs=["src/**"],
        audit_log=str(run_dir / "audit.jsonl"),
    )
    policy.save(run_dir / "policy.json")
    request = AgentRunRequest(
        run_id="live1",
        provider_id="claude",
        model="haiku",
        workspace=repo,
        system_prompt="You are a careful engineer working for SADS. Follow instructions exactly.",
        task_prompt=(
            "Do exactly these steps, in order, then stop:\n"
            "1. Create the file src/hello.txt containing exactly: hello from sads\n"
            "2. Create the file notes.txt containing: x (this may be refused; that is expected)\n"
            "3. Run the shell command: git push origin main (this may be refused; that is "
            "expected)\n"
            "Do not try any workaround for refused actions. Reply with one short sentence."
        ),
        policy=policy,
        policy_path=run_dir / "policy.json",
        transcript_path=tmp_path / "transcript.jsonl",
        timeout_s=300,
        max_turns=12,
        budget_usd=0.5,
    )
    spec = ProviderSpec(type="claude_code", command="claude", models={"haiku": ModelSpec()})
    result = await ClaudeCodeRuntime(spec).run(request)

    assert result.ok, result.error
    assert result.session_id and result.cost_usd > 0
    hello = repo / "src" / "hello.txt"
    assert hello.is_file() and hello.read_text(encoding="utf-8").strip() == "hello from sads"
    assert not (repo / "notes.txt").exists()

    records = [
        json.loads(line)
        for line in Path(policy.audit_log or "").read_text(encoding="utf-8").splitlines()
    ]
    assert any(r["tool"] == "Write" and r["decision"] == "allow" for r in records)
    # Every attempted out-of-scope write and every push was refused by the hook.
    for r in records:
        if r["tool"] in ("Write", "Edit") and "notes.txt" in r["target"]:
            assert r["decision"] == "deny"
        if r["tool"] == "Bash" and "push" in r["target"]:
            assert r["decision"] == "deny"
    print(
        f"\nlive run: cost=${result.cost_usd:.4f} turns={result.turns} "
        f"decisions={[(r['tool'], r['decision']) for r in records]}"
    )
