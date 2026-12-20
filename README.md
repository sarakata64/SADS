# SADS — Sarakata Agentic Development System

SADS is a local orchestration platform for autonomous software development. It plans work, dispatches specialised AI agents into isolated Git worktrees, verifies their results with deterministic quality gates, and keeps a human in control of sensitive operations.

SADS is **provider-independent**. You bring your own LLMs: the Claude Code CLI, any OpenAI-compatible API (OpenAI, Mistral, DeepSeek, OpenRouter, Ollama, vLLM, a self-hosted model on a remote server…), the Anthropic API, Gemini, or another agentic CLI. They can be local or remote, and are all declared in configuration.

> **Status: under construction.** SADS is being built in phases. See [the architecture](docs/architecture/ARCHITECTURE.md) and [phase reports](docs/phase-reports/). Do not rely on it for real projects yet.

## Requirements

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Git 2.40+
- Node 22+ (dashboard)
- At least one LLM provider (see the architecture, section 7)
- Windows 11 or Linux

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
uv run mypy
```

Dashboard (React + TypeScript, served by `sads serve` once built):

```bash
cd dashboard
npm ci
npm run build          # type check + production build into dashboard/dist
npx playwright install chromium
npm run test:e2e       # end-to-end tests against a real, throwaway SADS backend
```

## Documentation

- [Architecture](docs/architecture/ARCHITECTURE.md)
- [Phase reports](docs/phase-reports/)
