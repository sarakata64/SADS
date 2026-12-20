# Phase 2 — Core backend

Date: 2026-12-20 · Result: **passed**

## Delivered

| Module | Content |
|---|---|
| `sads/core/settings.py` | `SADS_*` settings. `SADS_HOME` defaults to `%LOCALAPPDATA%\SADS` (Windows) or `~/.local/share/sads` (Linux). Derived paths and `ensure_dirs()` |
| `sads/core/logging.py` | JSON-lines logging, one rotating file per channel (`application`, `agents`, `providers`, `security`) |
| `sads/core/enums.py`, `errors.py` | Domain enums and exception hierarchy |
| `sads/db/models.py` | `Project`, `Mission`, `Task` (optimistic locking via `version`), `TaskDependency`, `Run`, `GateResult`, `Approval`, `AuditEvent` (hash-chain columns), `Event` (monotonic `seq`) |
| `sads/db/types.py` | `UTCDateTime`: rejects naive datetimes and always returns UTC-aware values, including on SQLite |
| `sads/db/session.py` | Engine factory. SQLite runs in WAL mode with foreign keys on, `busy_timeout=5000` and `synchronous=NORMAL` |
| `sads/db/migrations/` | Alembic environment (batch mode for SQLite) + revision `0001` |
| `sads/orchestrator/state_machine.py` | 14-state transition table, guards, attempt accounting, lease release on terminal states, one `Event` per transition |
| `sads/orchestrator/events.py` | `record_event` (transactional) + thread-safe `EventBus` that publishes **only after commit** |
| `sads/security/tokens.py` | 256-bit API token, created atomically, constant-time comparison, `SADS_API_TOKEN` override (≥ 32 chars) |
| `sads/api/app.py` | FastAPI app. `/livez` (public, minimal). `/api/v1/health` and `/api/v1/events?after=<seq>` are behind the bearer token |
| `sads/cli.py` | `sads init`, `db upgrade`, `token show`, `health`, `serve` (refuses non-loopback binding without `--allow-remote`), `version` |

## Guarantees enforced by code and covered by tests

- `Task.state` cannot be assigned directly on a persisted task. A validator raises `DirectStateMutationError`, so the state machine is the only path.
- All 196 `(from, to)` state pairs are tested: allowed pairs succeed, all others raise and change nothing.
- Every state can be reached from `PENDING`. Every non-terminal state can reach a terminal state and can be cancelled.
- `DONE` requires all of the following:
  - at least one mandatory gate (for code tasks);
  - a recorded head commit;
  - a **passed** result for every mandatory gate **at that exact commit**.

  `skipped`, `failed` and `error` never count, and neither does a pass at another commit.
- `READY` requires every dependency `DONE`.
- A retry is refused once attempts are exhausted. Only a `user:*` actor can re-queue a `NEEDS_HUMAN` task.
- Integration after `AWAITING_APPROVAL` requires an **approved** `merge_protected` approval.
- Concurrent writers are detected (optimistic lock → `ConcurrentModificationError`).
- Events from rolled-back transactions are never broadcast. Delivery works from worker threads.
- Models and migrations cannot drift: Alembic's `compare_metadata` must be empty. Migrations are reversible.

## Verification (actual output)

```
$ uv run pytest -q
270 passed, 1 warning in 32.41s
$ uv run ruff check . && uv run ruff format --check .
All checks passed!
$ uv run mypy
Success: no issues found in 23 source files
```

Coverage: **96 % overall**, `state_machine.py` 100 %, `models.py` 100 %, `events.py` 98 %, `api/app.py` 94 %, `cli.py` 84 %.

Manual end-to-end check against a real server process, with a throwaway `SADS_HOME`:

```
$ sads init && sads health
schema: 0001 (head 0001)
ok
$ curl /livez                                  -> {"status":"ok"}
$ curl /api/v1/health (no token)               -> 401
$ curl /api/v1/health (Bearer token)           -> {"status":"ok", ... "database":{"ok":true}, "schema":{"ok":true,"detail":"at 0001"}, ...}
$ sads serve --host 0.0.0.0                    -> refusing to bind to 0.0.0.0 ..., exit 2
```

## Defects found and fixed during the phase

1. **`sads health` crashed** (`OperationalError: unable to open database file`) when SADS was not initialised. It now reports `not initialised: run 'sads init'` with exit code 1, and does not create a database as a side effect. Regression tests added.
2. **Concurrent-modification error was masked.** Building the error message re-read `task.id` from a session already invalidated by the failed flush, which raised `PendingRollbackError` instead. The id is now captured before the flush.

## Known limitations (deliberate, scheduled)

- The API token is stored in a per-user file. Moving it to the OS keychain is phase 6.
- The `AuditEvent` table exists, but the hash-chain writer and verifier are phase 6.
- The WebSocket endpoint is phase 7. The event bus it will use is already implemented and tested.
- Warning `StarletteDeprecationWarning` (TestClient with `httpx`) is from an upstream library and has no functional effect. It will be revisited when the dashboard tests are written.
