# SADS — Sarakata Agentic Development System

SADS is a local orchestration platform for autonomous software development. It plans work, dispatches specialised AI agents into isolated Git worktrees, verifies their results with deterministic quality gates, and keeps a human in control of sensitive operations.

SADS is **provider-independent**. You bring your own LLMs: the Claude Code CLI, any OpenAI-compatible API (OpenAI, Mistral, DeepSeek, OpenRouter, Ollama, vLLM, a self-hosted model on a remote server…), the Anthropic API, Gemini, or another agentic CLI. They can be local or remote, and are all declared in configuration.

> **Status: 0.1.0, first complete version.** All ten build phases are done and tested, including whole missions run end to end by real models. Read the [readiness assessment](docs/readiness.md) before relying on it: it is a single-user tool for your own machine.

![The SADS dashboard: agents at work, a live timeline of agent runs, and runs over the last 24 hours](docs/images/dashboard-overview.png)

<details>
<summary>The Charts page (dark mode)</summary>

![The Charts page: runs by role, agents at work, run duration and cost over 24 hours](docs/images/dashboard-charts.png)

</details>

*Screenshots of the real dashboard, filled with demonstration data. It is also available in French.*

## Quick start

```sh
git clone https://github.com/sarakata64/SADS.git && cd SADS
sh scripts/install.sh              # Windows: powershell -ExecutionPolicy Bypass -File scripts\install.ps1
sads provider init-claude          # or declare any other LLM in providers.yaml
sads project init ~/work/my-site --template static-web --description "What it is, for whom"
sads up                            # API, dashboard and scheduler; opens the dashboard signed in
```

`sads project add /path/to/repo --accept-proposal` registers an existing repository instead. Then create a mission from the dashboard, or with `sads mission create <project> "<goal>"` followed by `sads mission plan-auto <id>`. If something does not progress, run `sads doctor`. Docker: `docker compose -f docker/compose.yaml up -d --build`.

## Requirements

- Python 3.12 (installed by uv) and [uv](https://docs.astral.sh/uv/)
- Git 2.40+
- Node 22+ (to build the dashboard)
- At least one LLM provider
- Windows 11 or Linux; Docker optional

## Development

```bash
uv sync
uv run pytest                  # unit, integration and end-to-end tests
uv run pytest -m live          # with a real provider (costs a few cents)
uv run pytest -m packaging     # install scripts and Docker image on clean environments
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

- **En français :** [documentation en français](docs/fr/README.md), avec deux tutoriels pas à pas ([site vitrine](docs/fr/tutoriel-site-vitrine.md), [application desktop en C++](docs/fr/tutoriel-app-stock-cpp.md)), le [guide d'utilisation](docs/fr/guide-utilisateur.md) et toute la documentation de référence
- [Installation](docs/installation.md)
- [User guide](docs/user-guide.md)
- [Configuration reference](docs/configuration.md): every setting in one page
- [Worked example](docs/configuration-example.md): configure SADS and build a static website, step by step, with every command
- [Worked example, C++](docs/configuration-example-cpp.md): a Windows desktop application in C++ (CMake, MSVC), from the template to delivery
- [Integration](docs/integration.md): bring an existing repository in, run the same checks as SADS in CI (`sads project check`), drive SADS from scripts, notify Slack, Teams, Discord or any program (webhooks)
- [Configuring providers](docs/providers.md): models, ranks, capabilities, budgets, routing
- [Agents, skills and prompts](docs/agents.md): the 22 roles, skills, and exactly what an agent receives
- [HTTP API](docs/api.md) and its [OpenAPI document](docs/api/openapi.json)
- [Security](docs/security.md)
- [Operations](docs/operations.md): services, monitoring, backup and restore, upgrades, troubleshooting
- [Charts, Prometheus, Alertmanager and Grafana](docs/observability.md): the Charts page, the Prometheus endpoint, a ready Grafana dashboard, and alerts sent to your team
- [Readiness assessment](docs/readiness.md)
- [Architecture](docs/architecture/ARCHITECTURE.md) and [phase reports](docs/phase-reports/)

## License

[MIT](LICENSE): anyone may use, modify and redistribute SADS, including commercially, provided the copyright notice is kept.
