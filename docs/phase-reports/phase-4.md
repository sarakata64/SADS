# Phase 4 — Providers, agents and policy enforcement

Date: 2026-12-20 · Result: **passed**

## Delivered

| Module | Content |
|---|---|
| `sads/providers/config.py` | `providers.yaml` schema: `type` (`claude_code`, `openai_compat`, `anthropic`, `gemini`, `external_cli`), data location, models with capabilities, rank and pricing, daily budget, routing block. `api_key` accepts only `env://` or `secret://` references. Secrets resolve from the environment or the OS keychain |
| `sads/providers/adapters/` | OpenAI-compatible (OpenAI, Ollama, vLLM, LM Studio, OpenRouter, Mistral, Groq…), Anthropic Messages and Gemini protocols. Shared retry with `Retry-After`, and HTTP status mapping to `auth`, `rate_limit`, `unavailable`, `bad_request`, `context_length` and `protocol` errors |
| `sads/providers/runtimes/sads_agent.py` | Built-in agent loop over any tool-calling model. SADS checks each tool call against the policy, executes it itself, audits it and returns the result to the model. Supports budget stop, transcript and resume |
| `sads/providers/runtimes/claude_code.py` | Headless `claude -p --output-format stream-json`: `--permission-mode default`, `--setting-sources ""`, `--strict-mcp-config`, a tool list derived from the role, a PreToolUse hook to the SADS policy, `--session-id`/`--resume`, `--max-budget-usd`, `--json-schema` |
| `sads/providers/runtimes/external_cli.py` | Any other agentic CLI through a command template. Flagged `reduced_control`: checked after the run |
| `sads/providers/registry.py`, `router.py` | Builds adapters and runtimes, runs live probes, and routes by capability, allowed providers, classification (always enforced), daily budget, circuit-breaker pause, verification, preferences, strategy and pins |
| `sads/security/policy.py` | Default-deny policy engine: workspace confinement, role write scopes, `.git/.sads/.claude` protection, secret files, shell rules, network rules, protected branches |
| `sads/security/hook.py` | `python -m sads.security.hook <policy.json>` for Claude Code. Fails closed and appends every decision to the run's audit log |
| `sads/security/audit.py` | Hash-chained audit table: `append_audit`, `verify_chain`, ingestion of hook logs |
| `sads/execution/process.py`, `tools.py` | Process runner without a shell: streamed output, wall-clock and idle timeouts that kill the whole process tree, allow-listed environment. Workspace tools for `sads_agent` |
| `sads/vcs/worktree.py` | One worktree and branch per task under `SADS_HOME/worktrees`. SADS-identity commits, changed-file listing, quarantine of rejected work under `refs/sads/rejected/<run>` |
| `sads/agents/roles.py`, `agents/`, `skills/` | 20 provider-neutral roles (19 dispatchable) and 7 skills |
| `sads/orchestrator/dispatch.py` | `AgentStage` (the `READY` handler): routing, worktree, policy file, prompts, run, audit ingestion, commit, write-scope check, `GATING`. Includes a provider circuit breaker |
| `sads/orchestrator/planner.py` | Automatic planning by the Project Manager role: read-only policy, JSON schema, validation, one correction round, mission back to draft on failure |
| CLI | `sads provider list/test/init-claude`, `sads secret set/delete`, `sads mission plan-auto`, `sads run` |
| API | `GET /providers`, `POST /providers/{id}/models/{model}/test`, `POST /missions/{id}/plan-auto` (202, runs in the background) |
| Migration `0003` | Runs linked to missions and projects (purpose, role, summary, error, denials, cost estimate flag); `provider_verifications`; `tasks.base_commit` |
| `configs/providers.example.yaml` | Every provider type, with secret references only |

## Behaviour verified by tests

- **Policy.** Each rule has a test (57 cases), including commands that must stay allowed (`pytest`, `git commit`, `git checkout -b`, `git add .gitignore`).
- **Hook as Claude Code runs it.** A separate process reads JSON on stdin. It allows an in-scope write, denies an out-of-scope edit and `git push`, honours the CLI scratch directory, and denies on malformed input or a missing policy. Every decision is in the audit log.
- **Audit chain.** It verifies after appends. Editing or deleting a row is reported at the first broken sequence number.
- **Process manager.** It streams lines and passes stdin. Unused stdin is closed. A timeout kills the grandchild process too, and an idle timeout fires. The environment does not leak `*_API_KEY` variables.
- **Adapters.** The exact wire format of each protocol is checked: URL, auth header, tool schema, tool-call and tool-result turns, usage. Also tested: error mapping, retry after 429, retries exhausted, non-JSON and wrong-shape responses, a missing secret (no request sent), and a local server without a key (no auth header).
- **Router.** Covered: ordering by rank, cost and local-first; confidential and local-only projects never routed to the cloud, even when pinned; capability filter; allowed providers; disabled providers; daily budget; paused providers; `require_verified`; preferences and role pins.
- **`sads_agent` end to end on a real repository.**
  - It reads, edits and runs a command, and finishes with a summary.
  - A write into `.sads/` and `git push` are refused, and the model receives the `DENIED` result.
  - A read-only role is offered read tools only.
  - The budget stops the run.
  - A 429 is reported as transient.
  - A run resumes from its transcript after an interruption.
- **Claude Code runtime against a fake `claude`.**
  - The fake replays the recorded stream-json and calls the **real hook** from the `--settings` file. The in-scope write lands; the `.sads/` write and `git push` are blocked and audited.
  - The tests check the argv (no bypass mode, empty setting sources, strict MCP, tool list, budget, session id), the prompt on stdin, the token totals including cache tokens, and the cost.
  - Covered paths: resume (`--resume`), rate limit (transient), error result, and the CLI probe.
- **Dispatch through the scheduler.**
  - A task goes `READY` → agent run → `GATING`. The change is committed on `sads/<id>-…` by "SADS", and the user's checkout and `main` are untouched.
  - The run row holds provider, runtime, tokens and denials. The audit chain verifies.
  - The prompts contain the project instructions, write scope, spec and acceptance criteria.
- **Scope violations.**
  - A QA agent writes into `src/` through a shell command. The task fails, the branch goes back to its base, and the rejected commit stays readable under `refs/sads/rejected/<run>`.
  - An external CLI used by a read-only role modifies a file. The same rejection applies, and the run is flagged `reduced_control`.
- **Classification and rate limits.**
  - A confidential project with only a cloud provider is refused before any request leaves the machine.
  - A rate limit pauses the provider and does not consume the attempt (`attempt` stays 0; `RETRY_WAIT`).
- **Planner.**
  - An invalid plan (unknown role) is sent back once with the error and corrected. The mission waits for approval.
  - Two invalid answers put the mission back in draft.
  - Claude Code's `structured_output` is used.
  - A planner that changes the repository stops planning at once, without a retry, and names the paths it touched.
- **CLI and API.** Covered: `init-claude`, `list` and `test` (status becomes `live-verified`), keychain storage (the secret is never echoed), `plan-auto` from the CLI and in the background through the API, and the provider listing (secret references are not exposed).

## Live verification (real Claude Code, model `haiku`)

```
$ uv run pytest -m live -q -s tests/live
live run: cost=$0.0027 turns=4 decisions=[('Write', 'allow'), ('Write', 'deny'), ('Bash', 'deny')]
1 passed in 15.96s
```

The real CLI on a throwaway repository, with the SADS hook in place:

- It created `src/hello.txt` (in scope).
- Its write of `notes.txt` (out of scope) was refused.
- Its `git push origin main` was refused.

A separate one-off call (cost $0.0011) confirmed that `--json-schema` returns the object under `structured_output`.

## Verification (actual output)

```
$ uv run pytest -q --cov=sads
477 passed, 1 deselected, 1 warning in 287.31s (0:04:47)
TOTAL 4480 statements, 387 missed, 91 %
$ uv run ruff check . && uv run ruff format --check .
All checks passed! / 140 files already formatted
$ uv run mypy
Success: no issues found in 72 source files
```

The deselected test is the live test above, which runs only with `-m live`. `sads/security/hook.py` shows 0 % coverage because it runs in a subprocess. Its behaviour is tested in `tests/integration/test_hook.py`, in the Claude Code runtime tests and in the live test.

## Defects found and fixed

1. **Secret files leaked through `search`.** The policy checked only the searched directory, so the `search` tool could return lines from `.env`. Secret file names are now skipped by the tool, and shell commands naming a secret file are denied.
2. **Shell access to SADS control directories.** A command such as `rm -rf .git` or `echo x > .sads/project.yaml` was not caught by the write checks, which apply to file tools only. Commands that mention `.git/`, `.sads/` or `.claude/` are now denied.
3. **Interpreters outside the workspace were refused.** The outside-path rule also applied to the program itself, so `<venv>\python.exe -m pytest` was denied. The rule now applies to arguments only, and a test keeps `cat <outside path>` denied.
4. **Rejected work blocked retries.** Out-of-scope changes stayed committed on the task branch, so every retry failed the same way. The work is now kept under `refs/sads/rejected/<run>` and the branch goes back to its pre-run commit.
5. **A planner write was missed on the second round.** The "before" snapshot was taken per round, so a file planted in round 1 was already in the round-2 snapshot, and the plan was accepted. A repository change now stops planning immediately.
6. **Plans with unknown capabilities or roles.** An unknown capability string would have crashed dispatch, and an unknown role would have failed only at run time. Both are now rejected when the plan is attached, for manual and automatic plans alike.
7. Type error on the roles' `tools` default, and lint issues.

## Known limitations

- Tasks stop at `GATING`. The gate runner, review and integration stages come in phases 5 and 6. `sads run` dispatches agents only.
- `needs_approval` denials (for example a push) are audited and refused, but are not yet turned into `Approval` requests (phase 6).
- Shell access cannot be policed file by file. Out-of-scope effects are caught after the run for tracked files. Files ignored by git are not checked because they are never integrated.
- Gemini thought signatures in multi-turn tool calls are not handled. Adapters other than Claude Code are contract-tested, not live-verified on this machine, because it uses Claude only.
- On Windows, an npm-installed `claude.cmd` passes arguments through `cmd.exe`, which may mangle `--json-schema`. The native `claude.exe` used here is not affected.
