# SADS — Sarakata Agentic Development System
## Implementation architecture

Status: **approved for implementation** (2026-12-20) · Applies to phases 2–10

SADS is a local, provider-independent orchestration platform for autonomous software development. It plans work, dispatches specialised agents into isolated Git worktrees, verifies results with deterministic quality gates, and keeps humans in control of sensitive operations.

---

## 1. Design principles

1. **The orchestrator decides; models only execute.** Task state, scheduling, gates, merges and approvals are deterministic Python. No model is trusted to say "tests passed". SADS runs the gates itself and stores the evidence.
2. **Bring your own LLM.** Nothing in SADS assumes Claude. Every provider is declared in configuration: local or remote, CLI or HTTP API, with any number of models. Installations range from Claude Code only, to OpenAI only, to a self-hosted model on a remote GPU server, or any mix.
3. **Provider-neutral roles.** Agent roles are Markdown definitions. Each runtime renders a role into its own format.
4. **Capability honesty.** Each provider/model declares what it can actually do. A task is never routed, or failed over, to a model that lacks a required capability or that the project's data classification forbids.
5. **The DB is the source of truth.** Every state change is persisted before it takes effect. Killing SADS or an agent at any moment is recoverable.
6. **Isolation by construction.** There is one worktree per task, outside every repository. Per-project config, knowledge and budgets are keyed by `project_id`. Policy is enforced outside the model.
7. **No fictitious components.** Test doubles live only under `tests/`. Every provider shows its verification status (section 7.5); nothing is labelled operational without evidence.
8. **Cross-platform.** Windows 11 is the primary target and Linux is supported. Code uses `pathlib`, `platformdirs`, `psutil`, and no shell-specific syntax.

---

## 2. Reference environment and constraints

SADS is designed to run on a modest developer workstation. The reference machine has:

- 8 GB RAM, 4 logical cores;
- Python 3.12, Node 22, Git ≥ 2.40, optional Docker.

The constraints that follow from this:

- **Default concurrency is 2 agent runs.** It is configurable.
- **No mandatory server infrastructure.** SQLite (WAL) is the database. The queue is in-process and backed by the DB.
- **Postgres** (and pgvector) can be used later through SQLAlchemy/Alembic without code changes.
- **Docker is optional.** It is used for sandboxed quality gates and Linux deployment.

---

## 3. Technology choices

| Concern | Choice | Notes |
|---|---|---|
| Orchestrator / API | Python 3.12, FastAPI, asyncio | Single process |
| Persistence | SQLAlchemy 2.0 + Alembic on SQLite (WAL) | Postgres via `SADS_DATABASE_URL` later |
| Queue | DB-backed leases + asyncio scheduler | Instead of Redis/Celery, which is poorly supported on Windows and too heavy for 8 GB |
| Search / knowledge | SQLite FTS5 (BM25) | Optional embeddings through any configured embedding provider + `sqlite-vec` |
| Observability | Structured JSON logs, metrics tables | OpenTelemetry exporter behind a flag |
| Dashboard | Vite + React + TypeScript, no router or data library (hash routing, a small fetch hook) | Served as static files by FastAPI |
| Secrets | OS keychain via `keyring` (Windows Credential Manager, macOS Keychain, Secret Service) | Env-var fallback for headless Linux |
| Tests | pytest, pytest-asyncio, Playwright | `live` marker for tests that call a real provider, `packaging` marker for install and Docker image tests |
| Packaging | `uv`, `pyproject.toml` | `install.ps1` / `install.sh` (editable uv tool), Docker image (`docker/Dockerfile`, non-root, data in `/data`) with a compose file |

---

## 4. System overview

```
             ┌───────────────────── Dashboard (React/TS) ───────────────────────────┐
             │ projects · tasks · runs · live logs · git · gates · security · costs │
             │ approvals · knowledge · providers & settings                         │
             └──────────────────────────────┬───────────────────────────────────────┘
                                            │ 127.0.0.1, Bearer token, REST + WebSocket
┌───────────────────────────────────────────▼─────────────────────────────────────────┐
│ sads.api (FastAPI)                                                                  │
├─────────────────────────────────────────────────────────────────────────────────────┤
│ sads.orchestrator                                                                   │
│   planner ─► task DAG ─► scheduler (leases, priority, concurrency) ─► dispatcher    │
│   state machine · retries · timeouts · recovery · approvals · event bus             │
├───────────────────┬───────────────┬──────────────┬──────────────┬──────────────────┤
│ sads.providers    │ sads.execution│ sads.vcs     │ sads.quality │ sads.security    │
│ registry (config) │ process mgr   │ worktrees    │ gate runner  │ policy engine    │
│ router · budgets  │ stream parsing│ branches     │ evidence     │ hooks · audit    │
│ runtimes:         │ session store │ merge · diff │ review gate  │ secrets          │
│  claude_code      │               │              │              │                  │
│  sads_agent ──► completion adapters (openai_compat, anthropic, gemini, …)        │
│  external_cli     │               │              │              │                  │
├───────────────────┴───────────────┴──────────────┴──────────────┴──────────────────┤
│ sads.knowledge (per-project + global)          sads.monitoring (metrics, costs)      │
├─────────────────────────────────────────────────────────────────────────────────────┤
│ sads.db — SQLite WAL                            SADS_HOME (runtime data)             │
└─────────────────────────────────────────────────────────────────────────────────────┘
```

**Runtime data** lives in `SADS_HOME`. The default is `%LOCALAPPDATA%\SADS` on Windows and `~/.local/share/sads` on Linux. It holds `sads.db`, `config/`, `logs/`, `runs/`, `worktrees/`, `transcripts/` and `backups/`. Nothing in `SADS_HOME` is ever committed. `sads backup create` writes a consistent zip of it, verified by SHA-256 on restore, with the database copied through SQLite's online backup API. The API token, worktrees and locks are left out. `sads backup restore` never deletes existing data: it moves it aside. It refuses while a scheduler runs or the database is open, then rewrites stored paths to the new `SADS_HOME`, migrates the schema and verifies the audit chain (`sads.ops.backup`, [operations guide](../operations.md)).

Worktrees must live outside the SADS repository. Agent CLIs such as Claude Code load instruction files (`CLAUDE.md`) from parent directories, which would leak SADS's own instructions into project agents.

---

## 5. Core domain model

| Entity | Key fields |
|---|---|
| `Project` | id, name, repo_path, default_branch, protected_branches, classification (`public` / `internal` / `confidential` / `local-only`), allowed_providers, budgets, status |
| `Mission` | id, project_id, goal, status, provider_override, budget |
| `QueuedMission` | id, project_id, position, title, goal, status (`waiting` / `started`), roadmap_id, mission_id, added_by, started_at |
| `Roadmap` | id, project_id, spec_path, instructions, status (`planning` / `proposed` / `approved` / `rejected` / `failed`), proposal (titles and goals), error, run_id, decided_by/at |
| `Task` | id, mission_id, project_id, role, title, spec, acceptance_criteria, priority, depends_on[], required_capabilities[], state, attempt, max_attempts, timeout_s, branch, worktree_path, lease owner/expiry |
| `Run` | id, task_id, provider_id, model, runtime, session_id, pid, pid_create_time, heartbeat_at, started/ended, exit_code, tokens_in/out, cost_estimate, transcript_path, outcome |
| `GateResult` | id, task_id, run_id, gate, command, exit_code, status (passed/failed/skipped/error), duration, log_path, log_sha256, commit_sha |
| `Approval` | id, project_id, kind, payload, requested_by, status, decided_by, decided_at |
| `AuditEvent` | id, ts, project_id, run_id, actor, action, target, decision, reason, prev_hash, hash. Append-only, hash-chained |
| `KnowledgeEntry` | id, scope (`project:<id>` / `global`), kind, title, body, source |
| `Event` | id, ts, topic, project_id, payload. Feeds WebSocket streaming and replay |

### Task state machine

```
PENDING ─deps done─► READY ─lease─► RUNNING ─agent ok─► GATING ─pass─► REVIEW ─pass─► INTEGRATING ─► DONE
   │                   ▲               │                   │              │                │
   ▼                   │               ▼                   ▼              ▼                ▼
BLOCKED            RETRY_WAIT ◄─── INTERRUPTED / FAILED ◄──┴──────────────┴────────────────┘
                                       │ attempts exhausted
                                       ▼
                                  NEEDS_HUMAN

AWAITING_APPROVAL can be entered from REVIEW / INTEGRATING and returns there.
CANCELLED can be entered from any non-terminal state.
```

Every transition is one DB transaction that also writes an `Event`. Illegal transitions raise an error. Entering `DONE` requires passing evidence for every mandatory gate at the merged commit.

---

## 6. Orchestration

- **Planning.** A mission is planned by the Project Manager role in a read-only run, which produces a JSON task plan. The plan is validated against a schema, checked for cycles, and stored as `Task` rows. Only the roles the plan needs are instantiated. By default the plan waits for human approval before execution.
- **Mission queue** (`sads.orchestrator.queue`). A project's queue is an ordered list of goals (`mission_queue`). `QueueRunner` runs in the scheduler process next to the webhook relay (`sads run`, so also `sads up`): every 10 s, in a `BEGIN IMMEDIATE` transaction, it turns the first waiting goal of each project into a mission when the project has no open mission (none that is neither delivered nor cancelled) and scheduling is not paused, then has the Project Manager plan it. Delivery fast-forwards the default branch, so missions must run one after another on a project; the queue makes that sequence automatic without removing a human step: each plan and each delivery is still approved. A mission that fails or stays undelivered holds the queue. A planning run cut short when the scheduler stops sets its mission back to draft.
- **Roadmaps** (`sads.orchestrator.roadmap`). A person names a document of the repository (checked to be a file inside it, at most 2 MB). The Project Manager reads it in the same read-only run as planning (`planner.run_read_only`, run purpose `roadmap`, no mission) and returns a JSON `RoadmapProposal`: an ordered list of missions, each a title, a self-contained goal and an optional phase. One retry with the validation error as feedback. The person edits and approves the list (audited); the missions are appended to the queue. A request left in `planning` by a process that died is set aside after two hours.
- **Scheduling.** The asyncio loop picks `READY` tasks by priority, then age. It respects:
  - global concurrency;
  - per-project writer concurrency;
  - budgets;
  - provider health.

  It takes a DB lease before starting a task.
- **Dispatch** (`sads.orchestrator.dispatch.AgentStage`, the `READY` stage handler):
  1. The router chooses provider and model (section 7).
  2. The task's worktree is prepared and a per-run policy file is written to `SADS_HOME/runs/<run>/`.
  3. The system prompt is assembled from the role, its skills, the project's instructions, the effective write scope and the declared gates. The task prompt holds the spec, the acceptance criteria, the previous failure (on retry) and the handoff summaries of prerequisite tasks.
  4. After the run, SADS commits what the agent left under its own identity, ingests the hook's decisions into the audit chain and checks every changed path against the role's write scope. New files that only a build or tool cache produces (`__pycache__/`, `*.pyc`, `node_modules/`, `.pytest_cache/` and similar, `sads.vcs.worktree.is_cache_path`) are left out of that commit even when the repository does not ignore them. Running the tests must not turn their by-products into the change. Cache files the repository already tracks are committed as they are: tracking them is the project's choice.
  5. If a path is out of scope, the run's commit is kept under `refs/sads/rejected/<run>` and the task branch goes back to where it was before the run. The task fails with the list of offending paths.
  6. Otherwise the task moves to `GATING`.
  7. A shell command the policy refused with `needs_approval` (hard reset, checkout of a protected branch, a command that names a secret file) becomes an `Approval` request (`destructive_command` or `secret_access`) holding the exact command. Once a human approves it, later runs of that task get it in `RunPolicy.approved_commands`. That lifts only the refusals marked `needs_approval`, and only for that exact string. Pushing, publishing and ref administration are never approvable for an agent.
- **Gating, review, integration** (`sads.orchestrator.quality.GatingStage`, `ReviewStage`, then `IntegrationStage`): see section 10. A failed gate or a blocking review finding fails the attempt, and the evidence becomes the next attempt's feedback.
- **Timeouts and limits.** Each run has a wall-clock limit, an idle-output limit and a max-turns limit. On expiry the whole process tree is killed through `psutil`.
- **Retry.** Retries use exponential backoff, and the retry prompt includes the failure evidence.
- **Provider pauses** (`sads.providers.availability`, `sads.orchestrator.provider_pause`). A failure that is not the task's fault pauses the provider instead of consuming an attempt. `classify()` reads the runtime's error text into one reason: `credit` (no credit or quota left, HTTP 402, `insufficient_quota`: rechecked every 15 min), `usage_limit` (waits until the reset time when the message gives it), `rate_limit`, `outage`, `network`. The pause is a `provider.paused` event, so every process sees it: the router skips the provider, the task waits in `RETRY_WAIT` with its attempt given back, and the health check, `sads doctor` and the dashboard say why and until when. It ends at its time, when someone resumes the provider (`sads provider resume`, `POST /providers/{id}/resume`, a `provider.resumed` event that also wakes the waiting tasks), or when a live test of it passes. A reached daily budget works the same way: tasks wait for the next UTC day, and `budget.reached` is recorded once per provider and day. The router checks pauses and budgets after the fixed rules (capabilities, allowed providers, data location), so a task only waits for a provider that could actually do it.
- **Agent communication.** Agents communicate through artifacts the orchestrator controls: task handoff summaries, commits, review findings, and a per-mission message board injected into dependent tasks' prompts.
- **Crash recovery** runs at startup and on every scheduler tick:
  1. Find leases whose owner process is provably gone (host, pid and process start time) or whose lease expired.
  2. Close the task's open run as `INTERRUPTED`. If the agent process outlived its scheduler, stop its process tree, but only when both its pid and its start time match what SADS recorded at launch.
  3. Move the task to `RETRY_WAIT` (or `NEEDS_HUMAN` when attempts are exhausted). An interruption is not the task's fault, so it gives the attempt back, up to `FREE_INTERRUPTIONS` (3) interrupted runs per task; past that it counts, so a task that keeps bringing its scheduler down ends with a human. The worktree, with any uncommitted work, is kept as is.
  - Work the scheduler process is still doing is never reclaimed by that same process, even when its lease expired while the machine was asleep: its heartbeat renews the lease on wake-up.
  4. On the next dispatch, if the last run was interrupted and its provider is still eligible, the run **resumes**: Claude Code with `--resume <session>`, `sads_agent` by replaying its transcript. Other runtimes restart from the worktree's current state.

---

## 7. Provider layer — bring your own LLM

### 7.1 Two layers: runtimes and model adapters

A **runtime** is what actually performs an agent task inside a worktree. There are three kinds:

| Runtime | What it drives | Policy enforcement | Session resume |
|---|---|---|---|
| `claude_code` | The Claude Code CLI in headless mode (`claude -p --output-format stream-json`) | **Before execution**: Claude Code PreToolUse hook calls the SADS policy engine | yes (`--session-id` / `--resume`) |
| `sads_agent` | SADS's **built-in agent loop** over *any* completion model that supports tool calling | **Before execution**: SADS executes every tool itself | yes (JSONL transcript in `SADS_HOME/transcripts`, replayed on resume) |
| `external_cli` | Any other agentic CLI declared in config (e.g. Codex CLI, Gemini CLI, Copilot CLI, Aider) through a command template | **After execution only**: worktree isolation + diff scope check + gates. Marked "reduced control" in the UI | no |

A **model adapter** speaks one HTTP protocol, and the `sads_agent` runtime uses it. Adapters are also used for planning, review, summarisation and embeddings:

| Adapter type | Covers |
|---|---|
| `openai_compat` | OpenAI, Azure OpenAI, DeepSeek, Mistral, Groq, OpenRouter, Together, Ollama, vLLM, LM Studio, llama.cpp server, any self-hosted OpenAI-compatible endpoint — **local or remote** |
| `anthropic` | Anthropic Messages API (and compatible gateways) |
| `gemini` | Google Gemini API |

**The `sads_agent` runtime is what makes SADS independent of Claude.** A user who only has, say, an OpenAI key or a remote self-hosted model still gets full agentic development:

- read/search/edit files and run commands, all inside the worktree;
- every tool call checked by the policy engine and written to the audit log.

### 7.2 Configuration

Providers are declared in YAML. There are two layers:

- `configs/providers.example.yaml` in the repo documents every option.
- `SADS_HOME/config/providers.yaml` is the user's actual configuration. It is machine-specific and never committed.

The CLI offers `sads provider list`, `sads provider test <id> [--model m]` and `sads provider init-claude`. Secrets go to the OS keychain with `sads secret set <name>`. Other changes are made by editing the file. The API exposes `GET /api/v1/providers` and `POST /api/v1/providers/{id}/models/{model}/test`.

Each provider has a `type`: `claude_code`, `external_cli` (runtimes), or `openai_compat`, `anthropic`, `gemini` (adapters). A model of an adapter type runs under `sads_agent` when it declares `tool_use`; otherwise it is completion-only and cannot be dispatched as an agent.

```yaml
version: 1
providers:
  claude:                            # id chosen by the user
    type: claude_code
    command: claude                  # path or name on PATH
    models:
      opus:  { capabilities: [long_context], rank: 10 }
      haiku: { rank: 40 }

  team-gpu-server:                   # a remote self-hosted model
    type: openai_compat
    base_url: https://llm.example.internal/v1
    api_key: secret://team-gpu-server     # OS keychain reference (or env://VAR_NAME)
    data_location: self_hosted            # cloud | self_hosted | local
    daily_budget_usd: 5
    models:
      qwen-coder-32b:
        context_window: 131072
        capabilities: [tool_use, structured_output]
        pricing: { input_per_mtok: 0, output_per_mtok: 0 }

  codex-cli:
    type: external_cli
    command_template: ["codex", "exec", "{prompt}"]   # {prompt}, {prompt_file}, {model}, {workspace}
    models: { default: {} }

routing:
  strategy: quality                  # quality | cost | local-first
  preferences: [claude/opus]         # 'provider' or 'provider/model', best first
  role_overrides: { code-reviewer: team-gpu-server }
  require_verified: false
```

The capabilities a runtime adds (Claude Code: file edits, shell, tool use, structured output, sessions, sub-agents, web; `sads_agent`: file edits, shell, sessions; `external_cli`: file edits, shell) are added automatically and do not need to be declared.

Rules:

- **Secrets are never stored in YAML.** Only references are allowed: `secret://name` (keychain) or `env://VAR`.
- **Capabilities are declared by the user and can be checked.** `sads provider test <id>` runs a live probe: a short completion and, for models declaring `tool_use`, a tool call. For CLI runtimes it checks that the CLI runs (`--version`). The result is stored in `provider_verifications`.
- A `sads_agent` provider counts as agentic: it gains `edit_files` / `run_shell` through SADS's own tools. This requires the model to support `tool_use`.

### 7.3 Routing

1. Collect the task's `required_capabilities` from the role and plan. A role that writes adds `edit_files`, a role with shell access adds `run_shell`, a role with web access adds `web_access`.
2. Keep only providers/models that are enabled, not paused by the circuit breaker, and within their daily budget.
3. Keep only those whose capabilities are a superset of the requirement, and that can act as an agent.
4. Keep only those the project's `allowed_providers` list permits.
5. Keep only those whose `data_location` is compatible with the project classification: `local-only` allows only `local`, `confidential` allows `local` and `self_hosted`. **This filter is always applied; no override can bypass it.**
6. With `require_verified: true`, keep only models whose last live probe passed.
7. Rank by the user's `preferences` list, then by the strategy: `quality` (model `rank`), `cost` (declared price) or `local-first`.

An explicit pin moves matching candidates to the front: a task or mission `provider_override` first, otherwise the role's entry in `routing.role_overrides`. A pin that is not eligible is an error, not a silent fallback.

**Fallback** walks the remaining ranked list only, so it can never drop a capability or move confidential code to a cloud provider. Every routing decision is stored with its reason.

### 7.4 Costs and budgets

Implemented today: a daily budget per provider (`daily_budget_usd`, summed from recorded runs) and a per-task budget (`budget.per_task_usd` in `.sads/project.yaml`, passed to Claude Code as `--max-budget-usd` and enforced turn by turn in `sads_agent`). Mission and project budgets come with monitoring (phase 8). Costs are computed from:

- token usage reported by each provider;
- the `pricing` declared in config.

CLI runtimes that report their own estimate (Claude Code) are recorded as such. Subscription-based CLIs are shown as **estimated** cost and tracked mainly by usage. Raising a budget requires an approval.

### 7.5 Verification status

Every configured model shows one of three statuses (`sads provider list`, `GET /api/v1/providers`):

| Status | Meaning |
|---|---|
| `live-verified` | The last `sads provider test` passed against the real endpoint on this installation |
| `probe failed` | The last live probe failed |
| `unverified` | Configured but never probed |

Independently, every adapter and runtime is **contract-tested** in the SADS test suite against recorded wire formats (`httpx.MockTransport`, a fake `claude` CLI that replays the recorded stream-json and calls the real hook). Claude Code is also verified live by `uv run pytest -m live`. Other vendors are verified live by each user with their own credentials. `routing.require_verified: true` refuses unverified models.

Known limits: Gemini models that require thought signatures to be echoed in multi-turn tool calls are not handled yet. On Windows, a Claude Code installed as an npm `claude.cmd` wrapper receives arguments through `cmd.exe`, which may mangle the JSON passed to `--json-schema`; the native installer's `claude.exe` is not affected.

---

## 8. Agent roles

Roles live in `agents/<role>.md`. YAML frontmatter declares:

- `required_capabilities`;
- `write_scope` (path globs, enforced by policy);
- `tools`: categories among `read`, `write`, `shell`, `web`;
- `web`: whether web access is granted;
- `dispatchable`: `false` for the Master Orchestrator, which is SADS's own code;
- `skills`;
- `independent: true` for reviewers.

The body is a provider-neutral prompt.

| Role | Writes? | Write scope | Typical trigger |
|---|---|---|---|
| Master Orchestrator | — | deterministic code + planning prompt | every mission |
| Project Manager | no | — | mission → task plan |
| Software Architect | docs | `docs/**`, ADRs | design changes |
| Research Agent | no (web read) | — | unknown API / library |
| Backend, Frontend, Mobile, Systems, Database, AI, Network Engineers | yes | project source (per-project globs) | implementation tasks, matched by detected stack |
| DevOps Engineer | yes | CI, Docker, scripts | build / CI tasks |
| QA Engineer | tests | `tests/**`, test config | every implementation task |
| Security Auditor | no | — | every integration + scheduled |
| Performance Engineer | no by default | — | perf-sensitive tasks |
| Code Reviewer | no | — | every task, separate session from the author, preferably a different model |
| Reliability Engineer | no | — | error handling / recovery changes |
| Compliance Reviewer | no | — | dependency / licence changes |
| Documentation Agent | docs | `docs/**`, `README*`, `CHANGELOG*` | after integration |
| Release Manager | release files | `CHANGELOG*`, version files | release missions (approval required) |

**Skills** live in `skills/<name>/SKILL.md`: code-audit, testing, project-analysis, debugging, security-review, performance-analysis, release-management. They are injected into runs whose role lists them.

---

## 9. Projects, Git and worktree isolation

- **Registry.** Projects are added explicitly with `sads project add <path>`. The read-only scanner detects the stack and *proposes* a `.sads/project.yaml`. The user confirms it before anything is written to the project.
- **`.sads/project.yaml`** is versioned with the project. It declares:
  - classification;
  - default and protected branches;
  - gate commands;
  - writable globs per role;
  - allowed providers;
  - budgets;
  - extra agent instructions.
- **Per task**, the worktree is created with:
  ```
  git worktree add <SADS_HOME>/worktrees/<project>/<task> -b sads/<task-id>-<slug> <base>
  ```
  The agent's working directory is that worktree and nothing else.
- **Integration.** Each mission has an integration branch `sads/integration/<mission8>-<slug>`, created from the default branch. Task branches start from it.
  - Before each agent run, SADS merges the integration branch into the task branch. A conflict is left in the task worktree, and the agent's prompt lists the files to resolve. SADS never resolves a conflict by picking a side. Leftover conflict markers fail the run.
  - After review, the `INTEGRATING` stage merges the task branch (`--no-ff`) in a dedicated integration worktree, one merge at a time per mission. A conflict fails the attempt; the retry goes through the sync above.
  - The write-scope check covers only the task's own changes: it diffs from the merge base with the integration branch, so work merged in from other tasks is excluded.
  - A code task whose run leaves no change fails: a summary is not evidence.
- **Delivery.** `sads mission deliver <id>` (or `POST /missions/{id}/deliver`) on a completed mission creates a `merge_protected` approval naming the exact integration commit. A human approves it (`sads approval approve`). The next `deliver` then fast-forwards the default branch. If the default branch is checked out, its working tree must be clean; if it moved since the mission started, delivery is refused. A new commit on the integration branch after approval needs a new approval.
- **Locks.** Lock files in `SADS_HOME/locks` (exclusive create, owner = worker id) serialise:
  - worktree administration per repository;
  - merges per mission.

  A lock whose owner is provably dead, or that is older than six hours, is broken. Git commands are retried when another process briefly holds a git lock file, which is common on Windows.
- **Approvals.** These always require an `Approval`:
  - merges into protected branches;
  - pushes;
  - tags;
  - branch deletion.

  SADS never force-pushes.
- **Cleanup.** A task's worktree is removed once its branch is integrated; the branch is kept. Removal retries with backoff because Windows keeps files locked briefly after a process exits.

---

## 10. Quality engine

- **Who runs gates.** SADS runs every gate itself, never the agent (`sads.quality.gates.GateRunner`). A gate is an argv list declared in `.sads/project.yaml`. It runs with a timeout in the task worktree, which must be clean and at the recorded head commit. With `docker_image`, it runs in a container that mounts the worktree, with `--network none` unless `network: true`. Gates may write (caches, formatters, build output), so after the gates SADS resets the worktree to the gated commit and removes untracked files that are not ignored. Nothing a gate leaves behind reaches the review, whose read-only check would otherwise blame the reviewer, or the next attempt's commit.
- **Gates outside SADS.** `sads project check` (`sads.quality.check`) runs a repository's secret scan and mandatory gates with the same `GateRunner`, in declaration order, on the current checkout. It needs no SADS database and records nothing, so developers and CI run the contract the agents must meet. Gates always run in the order `project.yaml` declares them (`ProjectConfig.gates_in_order`), for tasks, mission verification and this command alike.
- **Steering while it runs** (`sads.orchestrator.control`, `/api/v1/scheduler`, `sads scheduler`). Pausing the scheduler and the number of tasks run at once are wishes stored as events (`scheduler.paused`, `scheduler.resumed`, `scheduler.concurrency`). Every scheduler reads them at each maintenance round: a pause stops new leases only, never work in progress. `POST /scheduler/start` starts `sads run` as a child of the API when no scheduler beats. Providers change in `providers.yaml` through `sads.providers.config.edit_providers` (switch, budget, address, command, timeout, data location, key reference, models, new or removed providers, routing; `/api/v1/providers`, the Providers page and `sads provider set`): the raw mapping is edited, the result validated before anything is written (a dry run comes first when a typed key must reach the keychain), the previous file kept as `.bak` and the new one moved into place. A typed key goes to the OS keychain as `secret://provider-<id>` and is deleted when the provider stops using it; `AgentServices.router()` reloads the file when its modification time changes, and keeps the last valid configuration when the new one does not validate.
- **Supervision.** `sads up` (`sads.cli_desktop.Supervisor`) starts the API and the scheduler only if they are not already running, then watches them: a child that exits is started again, and a service it reused from another process is replaced by its own once it stops answering (checked every 15 s). After 6 stops of one service within 10 minutes it gives up and exits with an error rather than hide a crash loop.
- **Environment.** Gates get the allow-listed base environment. An `env` entry `NAME` passes one host variable through; `NAME=env://VAR` or `NAME=secret://name` resolves a reference (OS keychain). Every injected value is replaced by `***` in the gate log.
- **Evidence.** Each gate result stores the command, exit code, duration, full log (`SADS_HOME/logs/gates/<task>/`) + SHA-256, and commit SHA.
- **Built-in secret scan.** It always runs as the first gate (`secret-scan`) on the files the task changed since its merge base. It uses high-signal patterns (provider key formats, private keys, tokens) and literal credential assignments with an entropy threshold. Findings name the file, the line and the kind, never the value. A line can be exempted with `sads:allow-secret` (documented fakes).
- **Independent review** (`REVIEW` stage). An agent with the `code-reviewer` role reads the diff in the task worktree under a read-only policy. It gets the gate results of the commit and answers with JSON: `verdict`, `summary`, `findings[severity, file, line, message]`.
  - The router's candidates are used, preferring a model that did not write the code; a same-model review is flagged `independent_model: false` on the `review.started` event.
  - `request_changes`, a blocking finding or an invalid answer fails the attempt; the formatted findings are the next attempt's feedback.
  - If the reviewer modified tracked files, its review is discarded. The worktree is always restored to the reviewed commit, and untracked files are removed.
  - Analysis tasks skip gates and review.
- **Completion rule.** `DONE` is impossible without a passing result for every mandatory gate at the task's exact head commit (state-machine guard).
- **Delivery rule.** Before delivery, `sads mission verify` re-runs the secret scan and every gate the mission's tasks required on the **integration commit**. It runs in a separate detached checkout (`verify-<mission>`), so a concurrent merge cannot change files mid-run. The results are stored against the mission (`gate_results.mission_id`). Delivery refuses any commit without that passing evidence, then still needs a human approval naming the same commit.
- **Missing tools.** A gate whose tool is missing is recorded `skipped (tool not installed)`. It is never recorded as passed.
- **Typical gates** (declared per project): build, unit tests, lint/static analysis, dependency audit, SAST, integration/e2e/performance.

---

## 11. Security

| Control | Implementation |
|---|---|
| Least privilege | Per-role tool allow/deny lists and write scopes. Claude Code never runs with `bypassPermissions`. `sads_agent` exposes only the tools the role allows |
| Policy outside the model | One policy engine, used by the Claude Code PreToolUse hook (`python -m sads.security.hook`) and by the `sads_agent` tool executor. It checks write scope, command allow/deny rules and paths outside the worktree. Unknown tools are denied by default |
| External CLIs | Run only in a worktree with an allow-listed environment. After the run, any change outside the role's write scope fails the task and the work is quarantined under `refs/sads/rejected/<run>`. Flagged `reduced_control` on the run's events |
| Shell commands | Denied: pushes, remote and global git config, hard resets, ref administration, privilege escalation, publishing, piping into a shell, network tools (unless the role has web access), any mention of `.git/`, `.sads/` or `.claude/`, any secret file name, and any argument path outside the worktree. The program itself may live anywhere (interpreters, compilers) |
| Destructive operations | Denied. Hard resets, checkouts of protected branches and commands naming secret files are flagged `needs_approval` and become an `Approval` request for that exact command (section 6). Pushes, publishing, ref and branch administration and root deletions are never approvable for an agent: SADS does them itself after approval |
| Protected branches | Enforced by `sads.vcs` and by the policy engine |
| Secrets | Kept in the OS keychain (`sads secret set`) or the environment and referenced (`secret://`, `env://`), never inlined. Never placed in prompts. Injected only into gate processes that declare them, and masked in gate logs. The built-in scanner blocks secrets in changes. The API token lives in `SADS_HOME/config/api_token` (mode 0600 on POSIX; on Windows, protected by the user profile ACL), not the keychain |
| Auditing | Append-only, hash-chained `audit_events`. `sads audit verify` (exit code 2 when broken) and `GET /api/v1/audit/verify` check the chain and report the first broken record |
| API | Bound to 127.0.0.1 by default. Random 256-bit bearer token created at install. The WebSocket takes the same token in its first message, never in the URL. No CORS: the dashboard is served from the API's own origin, under a strict CSP. Sign-in links (`sads up`, `sads open`) carry a one-time 256-bit code in the URL fragment, valid 60 s; only its SHA-256 is stored (`SADS_HOME/login-codes`), and claiming it is an atomic rename, so it works exactly once (`sads.security.login_codes`, `POST /api/v1/auth/exchange`) |
| Data classification | Enforced by the router (section 7.3) |
| Resource limits | Concurrency caps, timeouts, max turns, budget caps, output-size caps |
| Network | Web tools denied except for the Research role. Gates can run in Docker, with `--network none` unless the gate sets `network: true` |
| Prompt injection | Repository content is treated as untrusted. Policy enforcement does not depend on model behaviour |

---

## 12. Knowledge

Implemented in `sads.knowledge.store`; entries live in `knowledge_docs`, with an SQLite FTS5 index (`knowledge_fts`, migration 0006).

- **Scopes.** Each entry is `project:<id>` or `global`. Every search runs `... MATCH :q AND scope IN (:global, :project)` in one static SQL statement. User text is turned into quoted terms, so FTS syntax such as `scope:`, `NEAR` or `OR` cannot widen the query. Tests assert that no search, listing, API call or agent prompt of one project shows another project's knowledge.
- **Sources:**
  - `repo`: Markdown committed under `.sads/knowledge/` on the project's default branch. It is read with `git show`, so uncommitted files and other branches are never indexed. A project is indexed when it is added or reloaded, and by `sads knowledge reindex --project`.
  - `global`: Markdown shipped in `knowledge/global/` (README excluded). It is indexed at `sads init` and by `sads knowledge reindex`.
  - `captured`: a **lesson**, written when a task reaches `DONE` after a real failure (not an interruption). It records what failed, from the last error, and what worked, from the handoff. There is one lesson per task.
  - `promoted`: a global copy of a project entry.
- **Use by agents.** At dispatch, the three most relevant entries for the task's title and spec, within its scope, are added to the task prompt under "Relevant knowledge" (at most 6,000 characters).
- **Human control.** Lessons and promoted entries can be edited (API, CLI, dashboard). Repository and shipped entries are edited in their files, then re-indexed. **Promotion** to global creates a `knowledge_promote` approval naming the entry's content hash. Approval copies exactly that content; if the entry changed after the request, the approval is refused and stays pending.
- Promoted entries are stored in the database (`SADS_HOME`), never written into the SADS repository.

---

## 13. Monitoring

- **Logs.** Structured JSON logs in `SADS_HOME/logs/{application,agents,providers,security}`, plus one transcript per run and one log per gate run.
- **Metrics** (`sads.monitoring.metrics`, `GET /metrics`, `sads metrics`) are computed on request from recorded facts:
  - per role/provider/model: runs, successes and failures, success rate over finished runs, average duration;
  - per gate: runs, pass, fail and skip counts, pass rate;
  - queue depth (`pending`, `ready`, `retry_wait`) and tasks by state;
  - tokens and cost per day and model (`GET /costs`, section 14).
- **Scheduler heartbeats.** Each scheduler writes `scheduler_heartbeats` on every maintenance round. A scheduler not seen for 60 s is reported as stopped, with its pid.
- **Prometheus** (`sads.monitoring.prometheus`, `GET /api/v1/metrics/prometheus`). The text format, computed from the database at each scrape: counters for runs, tokens, cost, gate results and selected events since the database was created, summaries for run and gate durations, gauges for tasks, missions, approvals, scheduler, providers and webhooks. Labels carry names only. `docker/observability/` holds Prometheus (token from a `credentials_file`), alert rules, an Alertmanager and Grafana with a provisioned data source and dashboard, published on 127.0.0.1. The Alertmanager posts alerts to `POST /api/v1/alerts/prometheus`, which records each as a `monitoring.alert` event (name, state, severity, summary, provider); the relay turns them into `alert.firing` / `alert.resolved` notices of the `problems` group. `tests/packaging/test_observability.py` runs the whole stack against a real SADS.
- **Time series** (`sads.monitoring.series`, `GET /api/v1/metrics/series`). Buckets aligned on the step (1 min to 1 day, at most 500); runs per group (at most 8 series, the rest folded into "other"), agents at work as the peak of simultaneous runs per bucket (a sweep over start and end times), duration average and p95 of runs ended in the bucket, cost, tokens, gates, tasks finished (from `task.state_changed`).
- **Team notifications** (`sads.notify`, `/api/v1/notifications`, `sads notify`). Webhooks are declared in `SADS_HOME/config/notifications.yaml` with their address as an `env://` or `secret://` reference (`sads.notify.config`). The relay (`sads.notify.relay.Relay`) runs as an asyncio task next to the scheduler in `sads run`, every 10 s, in a worker thread. Each webhook has a row in `notification_cursors`: in one `write_session` the relay reads the events after the cursor, turns the relevant ones into notices (`sads.notify.messages`: title, one sentence, project, link; EN or FR) and moves the cursor; it sends after the commit. Several schedulers therefore never claim an event twice. A notice whose 3 quick attempts failed goes to `notification_retries` (the notice itself, never the address) and is sent again after 1 min, 5 min, 15 min, 1 h, 3 h and 6 h, within 24 h; a retry being sent is leased for 5 minutes so that two processes do not send it together. Each failure stays on the cursor and is recorded as `notify.failed` with `retry_at` (`null` when SADS gives up). Retries of a removed webhook are dropped. A new cursor starts at the newest event; events older than 24 h are skipped; a round sends at most 20 notices per webhook. `sads.notify.send` formats for Slack, Teams (Adaptive Card), Discord and JSON (optional HMAC-SHA256 signature), and never puts the address in an error. Only `https://` addresses, or `http://` to the loopback, are accepted.
- **`/health`.** `status` and `checks` (database, schema, disk) describe what the API itself needs. `services` reports the scheduler and each configured provider (latest live verification, plus runs over the last hour; all-failure is flagged) without changing `status`: a stopped scheduler is information, not an API fault. A broken `providers.yaml` is reported there too.

---

## 14. Dashboard

A React + TypeScript single-page app in `dashboard/`, built with Vite into `dashboard/dist`. `sads serve` serves it at `/` on the API's own origin when the build exists (`SADS_DASHBOARD_DIR` overrides the location).

- **No other origin.** The page talks only to `/api/v1` on the same host. A strict CSP (`default-src 'self'`, no inline scripts or styles, `frame-ancestors 'none'`) is set on every non-API response. React escapes all text, including transcripts and diffs.
- **Authentication.** The user pastes the API token, which is checked before it is stored, or follows a one-time sign-in link (`/#/login/<code>`) that the page exchanges for the token, then removes from the address bar. The token is kept in `sessionStorage` only (gone when the tab closes, never in a URL). A 401 forgets it.
- **Live updates.** `WS /api/v1/ws` authenticates with its first message (`{"token", "after"}`), so the token never appears in a URL or access log. The socket streams rows of the `events` table by sequence number, which covers events committed by other processes, such as the scheduler started by `sads run`. A reconnecting client resumes after the last sequence it saw. Pages reload their data when an event arrives. An active run's transcript is polled, because agent activity is written to the transcript, not to the event table.
- **Pages:**
  - Start: readiness checks (provider, scheduler, project) and project choice, then two tabs. **One mission**: a goal, then mission creation and automatic planning. **Several missions, one after another** (`#/queue/<project>`): the mission queue, per project: the waiting goals in order (add several at once, one per paragraph; move, edit, remove), what the next one waits for, those already started with their mission's status; and a roadmap from a specification: the document's path and optional instructions, then the proposal to edit, reorder, trim and approve into the queue.
  - Overview: key figures (agents at work, tasks done, pending approvals, spent today against the daily budgets), a live timeline of agent sessions, tasks by state as one stacked bar, the latest events as sentences (`GET /events?latest=true`, then the socket), health checks. The timeline draws each run from its start to its end, or to now while it runs, ticking every second, and folds long idle stretches into a marked break so short sessions hours apart stay readable.
  - Projects: list, configuration as applied, reload, creation from a template, registration of an existing repository.
  - Missions & tasks: create, auto-plan, edit the proposed plan (`PUT /missions/{id}/plan`: allowed only while no task has activity; the old tasks are deleted, the new plan goes through `attach_plan`, and the edit is audited), approve the plan, cancel, preview the result, verify the integration, request delivery, a progress bar, a task board by pipeline stage, the dependency graph (SVG, one column per dependency level; nodes tinted by state, pulsing while an agent works; arrows solid once the prerequisite is done), the mission's agent sessions on one timeline, and task detail with requeue/cancel, the active run followed live, runs and gate evidence.
  - Runs: outcome, tokens, cost, refused actions, transcript.
  - Quality: gate results with logs and SHA-256.
  - Security: audit-chain verification, the audit log with a refusals filter.
  - Costs: daily budgets as meters (status also in words), spending per day as bars (hover or keyboard focus for values), and the table per day and model; estimates are flagged.
  - Approvals: a preview of what approval allows (the exact command, or the diff a delivery applies), then approve or reject with a reason.
  - Providers: routing (strategy, preferences, verified only); per provider its switch, budget, address, command, timeout, data location and key (typed into the keychain, or a reference); models with capabilities, rank, limits, prices, verification status and a live test after a cost warning; add and remove providers and models (`providerSettings.tsx`).
  - Knowledge: scope selector (global only, or one project plus global), search, read-only view of file-based entries, editing of lessons, promotion requests, re-indexing.
  - Monitoring: services (scheduler, providers), queue, run and gate statistics.
  - Charts: a time range (presets or dates), auto-refresh, grouping and project filter in one row, kept in the address (`#/charts?range=…`) so a view can be bookmarked or shared; totals with sparklines; panels in SVG with a crosshair shared by all panels, drag to zoom (with a back stack), legend entries that isolate a series, and a table view. Series keep their colour for the session (categorical slots handed out in a fixed order per kind of series); outcomes use the status colours with their names.
  - Settings: language, desktop notifications (opt-in, only while the tab is hidden; the tab title also counts unseen events), the scheduler card, team notifications (webhooks: add with the address going to the OS keychain, test, change the address, switch, remove; notices waiting to be sent again; message language), version, disconnect.
- **Preview.** `POST /api/v1/missions/{id}/preview` signs a link (HMAC-SHA256 keyed by the API token, over the mission, the exact commit and the expiry; 15 minutes). `GET /preview/<mission>/<commit>/<expires>/<sig>/<path>` serves blobs of that commit with `git cat-file`, never from a working tree, with `..`, `.git` and backslashes refused. Responses carry `Content-Security-Policy: sandbox` without `allow-scripts` or `allow-same-origin`, plus `script-src 'none'`: agent-written pages render with their stylesheets and images, but run no script and get an opaque origin, so they cannot reach the dashboard's storage or the API.
- **Observation API** used by the pages: `GET /runs`, `/runs/{id}`, `/runs/{id}/transcript`, `/gates`, `/gates/{id}/log`, `/audit`, `/costs`, `/approvals/{id}/preview`. Transcripts and logs are served only from inside `SADS_HOME`, whatever path a row holds.
- **Languages.** English and French. The French dictionary is type-checked against the English one, so a missing key fails the build. The choice is remembered in `localStorage`.

---

## 15. Repository layout

```
SADS/
├── README.md  CLAUDE.md  pyproject.toml  uv.lock  .env.example  .gitignore
├── sads/
│   ├── cli.py                     # `sads` command (cli_work, cli_agents, cli_ops, cli_desktop)
│   ├── core/                      # settings, paths, ids, errors, logging
│   ├── db/                        # models, session, repositories, migrations (alembic)
│   ├── orchestrator/              # engine, planner, scheduler, state machine, dependencies,
│   │                              # recovery, approvals, events
│   ├── projects/                  # registry, scanner, detector, project config schema, templates
│   ├── agents/                    # role loader/renderer, skills loader
│   ├── providers/                 # registry (YAML), capabilities, router, budgets, fallback
│   │   ├── runtimes/              # claude_code, sads_agent, external_cli
│   │   └── adapters/              # openai_compat, anthropic, gemini
│   ├── execution/                 # process manager, stream parsing, sessions, tool executor
│   ├── vcs/                       # git, worktrees, branches, merge, diff
│   ├── quality/                   # gate runner, built-in scanners, evidence, review
│   ├── security/                  # policy engine, hook entry point, audit, secrets
│   ├── knowledge/                 # store, indexer, retriever
│   ├── monitoring/                # metrics, health, costs, Prometheus text, time series
│   ├── notify/                    # webhooks: configuration, messages, formats, relay
│   ├── ops/                       # backup and restore of SADS_HOME, doctor, start at logon
│   └── api/                       # FastAPI app, auth, routes, schemas, websocket
├── agents/                        # provider-neutral role definitions
├── skills/                        # SKILL.md library
├── templates/                     # project templates for `sads project init`
├── configs/                       # *.example.yaml defaults (providers, routing, budgets, security)
├── knowledge/global/
├── workflows/                     # mission templates (feature, bugfix, audit, release)
├── dashboard/                     # React + TypeScript app
├── docker/                        # Dockerfile, compose.yaml, observability/ (Prometheus, Alertmanager, Grafana)
├── scripts/                       # install.ps1, install.sh
├── tests/                         # unit/ integration/ e2e/ live/ packaging/
└── docs/                          # architecture/, phase-reports/, api/openapi.json, installation,
                                   # user-guide, api, security, operations, readiness
```

---

## 16. Implementation phases

Each phase ends with:

- the test suite passing;
- a phase report in `docs/phase-reports/` that records actual results, including failures;
- updated docs;
- a commit and a `phase-N` tag.

| # | Phase | Exit criteria |
|---|---|---|
| 1 | Architecture + scaffolding | This document, repository skeleton, tooling (ruff, mypy, pytest) green |
| 2 | Core backend | Settings/paths, DB models + migrations, task state machine (exhaustive transition tests), event bus, FastAPI `/health` + token auth, `sads` CLI |
| 3 | Project registry + task engine | Project add/scan (read-only), `project.yaml` schema, missions/tasks/DAG with cycle detection, scheduler with leases/priorities/concurrency, recovery test that kills the scheduler mid-run |
| 4 | Providers + agents | YAML provider registry, router/budgets/fallback, `claude_code` runtime (live-tested), `sads_agent` runtime + `openai_compat`/`anthropic`/`gemini` adapters (contract-tested), `external_cli` runtime, policy engine + hook, role definitions + skills |
| 5 | Worktrees + parallelism | Worktree lifecycle, integration branch, parallel tasks without interference, Windows lock handling, interrupted-run resume |
| 6 | Quality gates + security | Gate runner + evidence, built-in secret scanner, review gate, "no DONE without evidence" enforced, approvals, audit chain, keychain secrets |
| 7 | Dashboard | All pages on the real API, live logs, approvals, provider management. Playwright tests |
| 8 | Knowledge + monitoring | FTS5 index, scoped retrieval with leak tests, lesson capture, metrics/costs pages |
| 9 | End-to-end | Real mission on a disposable fixture repo: plan → parallel tasks → gates → review → approval → integration; kill-and-recover scenario |
| 10 | Packaging + readiness | Install scripts tested on a clean environment, Docker image, backup/restore tested, user manual, API docs, security doc, production-readiness assessment |

---

## 17. Risks

| Risk | Mitigation |
|---|---|
| Provider quotas / rate limits stop long runs | Per-provider circuit breaker, pause and resume, fallback within allowed providers |
| Limited RAM with parallel agents and builds | Default concurrency 2, memory check before dispatch |
| CLI flags change between versions | Startup contract probe per CLI runtime, minimum versions in config |
| Weaker models in `sads_agent` produce poor code | Gates and independent review still apply, and per-role model preferences let strong models take hard roles |
| Windows file locks when removing worktrees | Retry, `git worktree prune`, deferred cleanup queue |
| Policy bypass | Default-deny for unknown tools, tests per tool category, post-run diff scope check for all runtimes |
| Adapters not verified live in CI | Contract tests in CI, `sads provider test` for users, verification status shown in the UI |
