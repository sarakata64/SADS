# Phase 9 — End to end

Date: 2026-12-20 · Result: **passed**

## Goal

Run whole missions on a throwaway fixture repository, the way a user would:
plan → parallel tasks → gates → review → approval → integration → delivery, with a hard kill of the scheduler and recovery.

## Delivered

| Part | Content |
|---|---|
| `tests/e2e/test_mission_e2e.py` | Black-box mission through SADS's own processes. It uses the CLI (`sads init`, `project add`, `mission plan-auto`, `run`, `mission deliver`, `audit verify`) and the HTTP API of a real `sads serve` process. The scheduler runs as its own process and is hard-killed mid-task. Runs in the default suite (about 70 s) |
| `tests/helpers/scripted_llm_server.py` | A scripted OpenAI-compatible chat server in its own process, reached over real HTTP by the built-in `sads_agent` runtime. Its answers depend only on the conversation it receives, so concurrent agents cannot disturb each other |
| `tests/helpers/e2e.py` | Shared driver: starts processes, waits, kills a process tree, calls the CLI and the API, builds the `calc` fixture repository |
| `tests/live/test_mission_live.py` | The same kind of mission run by the real Claude Code CLI: haiku plans and writes code, sonnet reviews. Daily budget of $3. Marked `live` |
| `sads run --retry-base-seconds` | First retry delay (default 30 s, doubles per attempt), so it can be tuned |

## Defects found by the end-to-end runs, and fixed

1. **Caches ended up in the agent's commit.**
   - **Problem:** SADS commits what an agent leaves with `git add -A`. In a repository without a matching `.gitignore`, running the tests left `__pycache__/*.pyc` files, and they were committed as part of the change.
   - **Fix:** `WorktreeManager.commit_all` now leaves out new files that only a build or tool cache produces: `__pycache__`, `*.pyc`, `node_modules`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.tox`, `.nox`, `.venv`, `.gradle`, `.DS_Store`, `Thumbs.db`. Cache files the repository already tracks are still committed.
2. **The reviewer was blamed for what the gates wrote.**
   - **Problem:** the gates ran the tests in the task worktree and rewrote tracked bytecode files. The review stage then found modified tracked files, attributed them to the reviewer and discarded a valid review. The task ended in `needs_human`.
   - **Fix:** after the gates, `GatingStage` resets the worktree to the gated commit and removes untracked, non-ignored files. This happens even if a gate crashes.
   - **Proof:** the regression test fails without the fix ("the reviewer modified tracked files ['README.md']; review discarded") and passes with it.
3. **The SADS policy hook refused Claude Code's `StructuredOutput` tool.**
   - **Problem:** that tool is how Claude Code returns the answer SADS requests with `--json-schema`. It was not on the allow-list, so the planner and the reviewers fell back to free text, which SADS then parsed. Found by the live mission.
   - **Fix:** the tool is mapped to the `meta` category; it has no side effect. After the fix, the live planner returns its JSON directly and no run records a denial.

ARCHITECTURE.md (sections on dispatch and on gates) describes both worktree rules.

## Scenario verified by the deterministic end-to-end test

The fixture is a git repository `calc` with `add`, its unit test, and `.sads/project.yaml`, which declares a `unit` gate (`python -m unittest`) and two parallel tasks.

1. **Setup.** `sads init`, the provider file (one provider with two models, `coder` and `checker`) and `sads project add` (it reads the committed `project.yaml`).
2. **Planning.** The mission is created through the API. `sads mission plan-auto` runs the Project Manager role, which proposes three tasks: `subtract` and `multiply` (independent) and `docs` (depends on both). The mission is `awaiting_plan_approval` and `docs` is `pending`. A human approves the plan through the API.
3. **Parallel work.** `sads run --max-concurrency 2` starts. The first agent runs of `subtract` and `multiply` overlap in time (checked on the recorded runs).
4. **Gate failure and retry.**
   - The first `multiply` is wrong, and its own test fails the `unit` gate.
   - The retry prompt carries "## Previous attempt failed" and the agent fixes the code. The `unit` gate then passes; the task needed 2 attempts.
5. **Independent review.**
   - Every code task is reviewed by `checker`, while all the code was written by `coder`.
   - Reviews are not discarded, so gate by-products no longer leak.
6. **Kill and recovery.**
   - While the `docs` agent is mid-run (its first turn is done; the model holds its answer to the second), the scheduler's whole process tree is killed. The lease owner's pid is part of that tree.
   - The task is still `running` until a new scheduler starts. The new scheduler sees that the owner is dead, closes the run as `interrupted` and requeues the task.
   - The agent resumes its conversation: the model receives turns 0, 1 and then 1 again, not a fresh start. The second run succeeds.
7. **Completion.** All three tasks are `done` and the mission is `completed`.
8. **Delivery.**
   - `POST /missions/{id}/verify` re-runs the gates on the integration commit and passes.
   - `sads mission deliver` only requests an approval; the user's `main` has not moved. Exactly one pending `merge_protected` approval names the verified commit.
   - After a human approves it through the API, delivery fast-forwards the user's checked-out `main` to that commit.
9. **Result.**
   - `main` has `calc/sub.py`, `calc/mul.py` (correct: `a * b`) and `docs/operations.md`, and `python -m unittest` runs 3 tests, all passing.
   - `sads audit verify` exits 0.
   - `/metrics` shows the failed and passed `unit` gates and runs by role and model.

No process started by the test survives it (checked after the run).

## Live mission (real Claude Code 2.1.332)

`uv run pytest -m live tests/live/test_mission_live.py -s`. Same fixture. Goal: add `subtract` and `multiply` with tests. Nothing was scripted.

First run, before fix 3 (passed, $0.0928). It revealed the `StructuredOutput` denial: the planner's summary read "The StructuredOutput call was refused by a SADS policy hook".

Second run, after fix 3:

```
planning  project-manager      haiku   succeeded  $0.0023  '{"tasks":[{"key":"subtract","role":"backend-engineer","title":"Add subtract(a, b'
task      backend-engineer     haiku   succeeded  $0.0029  'I added `subtract(a, b)` in `calc/sub.py` and its test in `tests/test_sub.py`, a'
task      backend-engineer     haiku   succeeded  $0.0024  'I added `multiply(a, b)` in `calc/mul.py` and its test in `tests/test_mul.py`, a'
review    code-reviewer        sonnet  succeeded  $0.0225  '{"verdict":"approve","summary":"The change matches the spec and mirrors add.py a'
review    code-reviewer        sonnet  succeeded  $0.0133  '{"verdict":"approve","summary":"The change matches the task and mirrors calc/add'
total $0.0434
test_add (test_add.AddTest.test_add) ... ok
test_multiply (test_mul.MulTest.test_multiply) ... ok
test_subtract (test_sub.SubTest.test_subtract) ... ok
Ran 3 tests in 0.000s
OK
1 passed in 197.56s (0:03:17)
```

The test also checks that:
- every code task has a passing `unit` gate on its exact head commit and an approving review by sonnet;
- the mission verifies and is delivered only after approval;
- the delivered code imports and computes correctly, and the audit chain is intact.

The kill-and-recovery scenario is not repeated live: the deterministic test covers it with the same runtime machinery, and Claude Code session resume is covered by `test_pipeline` and the phase 4 live test.

## Verification (actual output)

```
$ uv run pytest -q --cov=sads
TOTAL                                                                      6342    485    92%
578 passed, 2 deselected, 1 warning in 683.76s (0:11:23)
$ uv run ruff check . && uv run ruff format --check .
All checks passed!
180 files already formatted
$ uv run mypy
Success: no issues found in 90 source files
```

The 2 deselected tests are the `live` ones (`test_claude_code_live`, `test_mission_live`), run separately above. The warning is the existing Starlette deprecation notice about `httpx` in `fastapi.testclient`, a third-party module.

## Failures during the phase

- First end-to-end run: timed out waiting for the `docs` task. Cause: defect 2 (rooted in defect 1). `multiply` ended in `needs_human` after three discarded reviews. Fixed as described above.
- First live run: passed, but showed defect 3. Fixed, then the live run was repeated.

## Known limits

- Live coverage is Claude Code only, the only provider available on this machine. Other providers go through the same `sads_agent` path that the deterministic test exercises over real HTTP. Their adapters are contract-tested (phase 4).
- The cache list is fixed. A project with another cache directory should ignore it in `.gitignore`. After the gates, untracked files are removed anyway.
