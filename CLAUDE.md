# Working on SADS

This file guides AI agents that develop **SADS itself**. It is never given to agents that SADS dispatches into user projects. Those agents get their role definition from `agents/` through the runtime.

## Ground rules

- Read `docs/architecture/ARCHITECTURE.md` before changing structure. Architectural changes update that document in the same commit.
- SADS must stay **provider-independent**. No module outside `sads/providers/` may import a vendor SDK or assume a specific LLM.
- Never mark a feature as working without a test that exercises it. Test doubles live only in `tests/`.
- Runtime data belongs in `SADS_HOME`, never in the repository.
- Use `pathlib` and `psutil`. No shell-specific syntax: the code must run on Windows and Linux.
- No secrets in code, config examples, tests or logs.

## Commands

```bash
uv sync                 # install
uv run pytest           # tests (live provider tests excluded; run them with: uv run pytest -m live)
uv run ruff check .     # lint
uv run ruff format .    # format
uv run mypy             # type check (strict)
```

## Conventions

- Python 3.12, type hints everywhere, `mypy --strict` clean.
- Each task state change goes through `sads.orchestrator.state_machine`. Never update `Task.state` directly.
- Any session that reads rows and then writes must be opened with `sads.db.session.write_session`, which starts `BEGIN IMMEDIATE`. On SQLite, a deferred transaction whose snapshot predates another writer's commit cannot write at all ("database is locked").
- Every phase ends with a report in `docs/phase-reports/phase-N.md`. It holds the actual test output, including failures.
