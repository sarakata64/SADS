# Phase 3 — Project registry and task engine

Date: 2026-12-20 · Result: **passed**

## Delivered

| Module | Content |
|---|---|
| `sads/vcs/git.py` | Safe git wrapper: list arguments only, no prompts, `GIT_OPTIONAL_LOCKS=0`, credential redaction in remote URLs |
| `sads/projects/config.py` | `.sads/project.yaml` schema: gates as argv lists (strings are split without a shell), write scopes, classification, budgets, `max_parallel_tasks`. The default branch is always protected |
| `sads/projects/detector.py` | Detects Python, Node (npm/pnpm/yarn, frontend/backend/mobile), Rust, Go, Gradle/Android, Maven, CMake, .NET, Flutter and Docker. Proposes gates and roles |
| `sads/projects/scanner.py` | Read-only scan: git state, file statistics, stacks, existing config, proposed config, warnings |
| `sads/projects/registry.py` | Registration. Rejects non-root paths, overlapping projects, duplicate names, and paths overlapping SADS data or SADS code |
| `sads/orchestrator/dependencies.py` | Iterative cycle detection and topological ordering |
| `sads/orchestrator/missions.py` | Plan schema (`TaskPlan`), plan attachment, human-only approval (recorded as an `Approval`), cancellation, status roll-up |
| `sads/orchestrator/scheduler.py` | DB-leased stage handlers (`READY`, `GATING`, `REVIEW`, `INTEGRATING`), heartbeat, lost-lease cancellation, timeouts, retries with exponential backoff, dependency promotion and blocking |
| `sads/orchestrator/recovery.py`, `workers.py` | Reclaims leases whose owner is provably dead (host + pid + process start time) or whose lease expired |
| `sads/services.py` | Use cases shared by the API and the CLI |
| `sads/api/routes/work.py` | `/projects`, `/projects/scan`, `/missions`, `/missions/{id}/plan`, `/approve`, `/cancel`, `/tasks`, `/tasks/{id}/cancel`, `/requeue`. Domain errors map to 400/404/409/422 |
| `sads/cli_work.py` | `sads project scan/add/list/show`, `sads mission create/plan/approve/cancel/list/show`, `sads task list/show/cancel/requeue` |
| Migration `0002` | Project config snapshot, mission plan, task retry/handoff/plan key fields, with server defaults so existing rows upgrade |

## Behaviour verified by tests

- **Read-only scan.** A byte-for-byte fingerprint of the repository (including `.git`) is unchanged after a scan. It passed 5 consecutive runs after the fix below.
- **No unreviewed configuration.** A project cannot be added without either a reviewed configuration or an existing project file. `--write-config` refuses to overwrite.
- **Plans.** Plans with duplicates, unknown or self dependencies, cycles, invalid role names or undeclared gates are rejected. A code task cannot be planned in a project that has no mandatory gate.
- **Approval.** Nothing runs before a human approves the plan.
- **Dependencies.** They are executed in order. A task whose dependency fails permanently becomes `BLOCKED`, and finishes once a human re-queues the failed task.
- **Concurrency.** Global and per-project limits hold with **two scheduler instances sharing one database**: peak 1 for a project limited to 1, and peak ≤ 2 for a project limited to 2.
- **Failures.** A failure is retried and then succeeds. Exhausted attempts go to `NEEDS_HUMAN` with the error recorded. Backoff delays the next attempt.
- **Timeouts.** A timeout fails the attempt (`timed out after 1s`).
- **Cancellation.** A human cancellation stops running work through the heartbeat's lost-lease detection.
- **Evidence.** A stage that asks for `DONE` without gate evidence is refused and becomes a normal failure. With evidence recorded at the head commit, the task reaches `DONE`.
- **Crash recovery with a real process kill:**
  1. A separate scheduler process leases a task.
  2. Its entire process tree is hard-killed.
  3. `recover()` reclaims the task immediately (the lease still had one hour left), closes the open `Run`, and moves the task `INTERRUPTED` → `RETRY_WAIT`.
  4. A new scheduler completes it on attempt 2.
- **Recovery safety.** A live owner is never reclaimed. An owner on another host is reclaimed only after expiry.

## Verification (actual output)

```
$ uv run pytest -q
337 passed, 1 warning in 70.17s
$ uv run ruff check . && uv run ruff format --check .
All checks passed! / 65 files already formatted
$ uv run mypy
Success: no issues found in 43 source files
```

Coverage: 94 % overall. `dependencies.py` and `recovery.py` 100 %, `state_machine.py` 99 %, `missions.py` 98 %, `scheduler.py` 90 %.

## Defects found and fixed

1. **Scan was not read-only.** `git status` can rewrite `.git/index` to refresh its stat cache. The failure was intermittent and depended on timestamps. Fixed with `GIT_OPTIONAL_LOCKS=0` for every git call.
2. **Stale-snapshot writes.** Once SQLite transactions became explicit (needed for `BEGIN IMMEDIATE`), a session that read before another writer committed could not write ("database is locked"). The state machine now reports this as `ConcurrentModificationError`. The rule "read-then-write uses `write_session`" is documented in `CLAUDE.md`. Both conflict paths are tested.
3. **A refused stage result left a task leased.** If a handler requested a state its guard refused (e.g. `DONE` without evidence), `complete()` raised and the task stayed locked. Refusals now become ordinary failures with the reason recorded.
4. **Windows process tree.** A venv `python.exe` is a launcher whose child runs the code. Killing only the launcher would leave the worker alive. The recovery test kills the whole tree. Phase 4's process manager must do the same for agent CLIs.
5. **Requeue was too permissive.** It accepted any state that can reach `READY`. It is now limited to `NEEDS_HUMAN` and `BLOCKED`.

## Known limitations

- Session resume (instead of a fresh retry) for interrupted agent runs comes in phase 5, with worktrees.
- The scheduler has no CLI command yet: the stage handlers (agent execution) arrive in phase 4.
