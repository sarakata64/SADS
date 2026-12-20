# Phase 1 — Architecture and scaffolding

Date: 2026-12-20 · Result: **passed**

## Delivered

- `docs/architecture/ARCHITECTURE.md`: implementation architecture. It includes the provider-independent design: configurable providers, the `claude_code` / `sads_agent` / `external_cli` runtimes, and adapters for OpenAI-compatible APIs, Anthropic and Gemini.
- Repository skeleton: `pyproject.toml` (uv, hatchling), `sads` package, `sads` CLI entry point, `.gitignore`, `.env.example`, `README.md`, `CLAUDE.md`.
- Tooling: pytest (+ asyncio, coverage, `live` marker excluded by default), ruff, mypy strict.

## Architecture decisions taken at approval

- Providers are fully configurable, local or remote. SADS must work for users who have no Claude access. The `sads_agent` runtime (built-in agent loop over any tool-calling model) covers them.
- The reference development machine uses Claude Code only. As a result:
  - Claude Code is verified live;
  - other adapters are contract-tested against protocol-faithful local test servers;
  - the UI shows each provider's verification status.
- Default pilot for end-to-end tests: a disposable fixture repository created by the test suite.
- Repository documentation is in English. The dashboard will be bilingual (EN/FR).

## Verification (actual output)

```
$ uv run pytest -q
1 passed in 0.60s
$ uv run ruff check .
All checks passed!
$ uv run ruff format --check .
6 files already formatted
$ uv run mypy
Success: no issues found in 2 source files
```

## Defects found and fixed

- The `sads version` test failed (exit code 2). Typer treated the single command as the default command and rejected the `version` argument. The fix was an explicit `@app.callback()` to keep the CLI in command-group mode. The test now passes.
