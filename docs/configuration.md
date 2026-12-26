# Configuration reference

This page lists **every setting of SADS** in one place: what it does, its default, and when a change takes effect. Two guides explain the reasoning in more depth: [Configuring providers](providers.md) and [Agents, skills and prompts](agents.md). To see these settings used from start to finish, follow the [worked example](configuration-example.md).

## Where settings live

| # | What | File or source | Scope | A change takes effect |
|---|---|---|---|---|
| 1 | Installation | Environment variables `SADS_*` (or a `.env` file) | One process | At the next start of the process |
| 2 | Models | `<SADS_HOME>/config/providers.yaml` | This machine | From the next task, without restarting (the file is read again when it changes) |
| 3 | Project | `.sads/project.yaml` in the project repository | One project | After a reload: **Reload** on the Projects page, or `POST /api/v1/projects/<name>/reload` (no restart) |
| 4 | Mission plan | Proposed by `plan-auto`, or your own YAML/JSON (`sads mission plan`) | One mission | Fixed once the plan is approved |
| 5 | Roles | `agents/<role>.md` in the SADS checkout | All projects | At the next start of `sads run` and `sads serve` |
| 6 | Skills | `skills/<skill>/SKILL.md` in the SADS checkout | All roles that list them | At the next start of `sads run` and `sads serve` |
| 7 | Project knowledge | `.sads/knowledge/*.md` in the project repository | One project | After `sads knowledge reindex --project <name>` or a reload |
| 8 | Command options | `sads serve`, `sads run`, … | That command | Immediately |
| 9 | Dashboard | The browser | That browser | Immediately |
| 10 | Team notifications | `<SADS_HOME>/config/notifications.yaml` | This machine | `sads run`: within 10 seconds (the file is read on every round) |

---

## 1. Installation: environment variables

Every setting below is read from an environment variable prefixed `SADS_`. A `.env` file in the directory where the command is started is also read; environment variables win over it.

| Variable | Default | Meaning |
|---|---|---|
| `SADS_HOME` | `%LOCALAPPDATA%\SADS` (Windows), `~/.local/share/sads` (Linux) | Where SADS keeps all its data (see below) |
| `SADS_DATABASE_URL` | `sqlite:///<SADS_HOME>/sads.db` | Database. Only the built-in SQLite database is supported; backups require it |
| `SADS_API_HOST` | `127.0.0.1` | Address `sads serve` binds to. A non-loopback address also needs `--allow-remote` |
| `SADS_API_PORT` | `8765` | Port of `sads serve` |
| `SADS_API_TOKEN` | none | Overrides the token file. At least 32 characters. Never commit it |
| `SADS_MAX_CONCURRENCY` | `2` | Tasks `sads run` executes at once (1–64), unless `--max-concurrency` is given |
| `SADS_OWNER_NAME` | `owner` | Your name in the audit log: decisions taken with the token are recorded as `user:<name>`. Letters, digits, `.`, `_`, `-` |
| `SADS_MIN_FREE_DISK_BYTES` | `1000000000` (1 GB) | Below this free space, `/health` reports the disk as not OK |
| `SADS_DASHBOARD_DIR` | `dashboard/dist` next to the SADS sources | Where the built dashboard is served from |

### What `SADS_HOME` holds

| Path | Content |
|---|---|
| `sads.db` | Projects, missions, tasks, runs, gate results, approvals, audit chain, knowledge |
| `config/providers.yaml` | Your models (section 2) |
| `config/notifications.yaml` | Your webhooks (section 10). Addresses are references only |
| `config/api_token` | API token, created by `sads init` (owner-only file). Show it with `sads token show`. Delete it to rotate the token |
| `logs/<channel>/` | JSON-lines logs for `application`, `agents`, `providers` and `security`. Each file rotates at 10 MB and keeps 5 old files |
| `logs/gates/` | Gate logs: evidence, never rotated |
| `runs/<run>/` | Per-run policy and hook audit |
| `transcripts/` | Agent conversations |
| `worktrees/` | One git worktree per active task |
| `backups/` | Default location of `sads backup create` |
| `login-codes/` | Hashes of the one-time sign-in codes of `sads up` and `sads open` (owner-only, never backed up). Expired codes are purged |
| `up.pid` | The processes `sads up` started, so that `sads down` stops those and nothing else |
| `logs/up.log` | Output of `sads up` when it runs at logon (`sads service install`) |

---

## 2. Models: `providers.yaml`

Full explanation and examples: [Configuring providers](providers.md).

```yaml
providers:
  <id>:                       # lowercase letters, digits, - and _
    type: claude_code         # claude_code | openai_compat | anthropic | gemini | external_cli
    ...provider fields...
    models:
      <model id>:
        ...model fields...
routing:
  ...routing fields...
```

### Provider fields

| Field | Default | Meaning |
|---|---|---|
| `type` | required | How SADS talks to the model (see [provider types](providers.md#provider-types)) |
| `enabled` | `true` | `false` keeps the entry but never uses it |
| `description` | `""` | Shown on the Providers page |
| `data_location` | `cloud` | `cloud`, `self_hosted` or `local`: restricts which projects may use it (section 3, `classification`) |
| `command` | — | Program for `claude_code` (for example `claude`) |
| `command_template` | — | argv for `external_cli`; must contain `{prompt}` or `{prompt_file}` |
| `extra_args` | `[]` | Extra arguments for the CLI |
| `base_url` | — | API address. Required for `openai_compat` |
| `api_key` | none | `env://VAR` or `secret://name` only; a literal key is refused |
| `headers` | `{}` | Extra HTTP headers |
| `inherit_env` | `[]` | Environment variables passed to the agent process |
| `max_tokens_param` | `max_tokens` | Or `max_completion_tokens`, for APIs that require it |
| `timeout_s` | `600` | Per request to the model, 5–86400 |
| `max_retries` | `2` | Retries of one request after a transient error, 0–10 |
| `daily_budget_usd` | none | Daily cap: the provider is no longer chosen once the day's spending reaches it |
| `models` | required | At least one |

### Model fields

| Field | Default | Meaning |
|---|---|---|
| `rank` | `100` | Lower is preferred |
| `capabilities` | `[]` | Any of `edit_files`, `run_shell`, `tool_use`, `web_access`, `long_context`, `vision`, `structured_output`, `resumable_session`, `subagents`. The runtime adds its own: Claude Code provides all of them except `long_context` and `vision`. An API model with `tool_use` gains `edit_files`, `run_shell` and `resumable_session` |
| `context_window` | none | Informational |
| `max_output_tokens` | `8192` | Output limit per request (API types) |
| `pricing` | none | `{input_per_mtok, output_per_mtok}` in $: cost estimates and the `cost` strategy |

### Routing fields

| Field | Default | Meaning |
|---|---|---|
| `routing.strategy` | `quality` | `quality` (rank), `cost` (price), `local-first` (local, then self-hosted, then cloud) |
| `routing.preferences` | `[]` | Providers or `provider/model` tried first, in this order |
| `routing.role_overrides` | `{}` | Pin a role to a provider or model, for example `{code-reviewer: claude/haiku}` |
| `routing.require_verified` | `false` | Only use models that passed `sads provider test` |

### Commands

| Command | Use |
|---|---|
| `sads provider init-claude [--force]` | Writes a Claude Code entry |
| `sads provider list` | Validates the file and shows every model's effective capabilities |
| `sads provider set <id> [--enable/--disable] [--budget N] [--no-budget] [--base-url URL] [--command CMD] [--timeout S] [--key-ref env://VAR] [--key]` | Changes one provider in place (`''` removes a value; `--key` asks for the key and keeps it in the OS keychain as `secret://provider-<id>`) |
| `sads provider test <id> --model <model>` | Checks a model for real |
| `sads secret set <name>` / `sads secret delete <name>` | Stores or removes a key in the OS keychain, to use as `secret://<name>` |

---

## 3. Project: `.sads/project.yaml`

This file is committed in the project repository. `sads project scan <path>` proposes one, and `sads project add <path>` registers the project. Edit the file in the repository, commit, then reload the project.

```yaml
version: 1
name: mon-site
description: Site vitrine statique
classification: internal
default_branch: main
protected_branches: [main]
stacks: [static-web]
gates:
  site-check:
    command: [python, tools/check_site.py, site]
    timeout_s: 120
write_scopes:
  frontend-engineer: ["site/**"]
allowed_providers: [claude]
budget:
  per_task_usd: 1.0
max_parallel_tasks: 2
instructions: |
  Text added to every agent's system prompt for this project.
```

| Field | Default | Meaning |
|---|---|---|
| `version` | `1` | Format version (only 1) |
| `name` | required | Project name used in commands and the API: letters, digits, `.`, `_`, `-` (up to 100) |
| `description` | `""` | Free text |
| `classification` | `internal` | Which providers may see the code. `public` and `internal`: any. `confidential`: `self_hosted` or `local` only. `local-only`: `local` only |
| `default_branch` | `main` | Branch missions start from and are delivered to. Always protected |
| `protected_branches` | `[main, master]` | Branches agents can never check out or change. Delivery to them needs a human approval |
| `stacks` | `[]` | Detected or declared technologies (informational) |
| `gates` | `{}` | The checks a task must pass (below) |
| `write_scopes` | `{}` | Per role, the globs where it may write in this project. Replaces the role's own `write_scope` |
| `allowed_providers` | none (all) | Provider ids this project may use |
| `budget` | `{}` | Only `per_task_usd` is used: the cost limit of one agent session (task or review). Claude Code receives it as `--max-budget-usd`; the built-in agent loop stops when it is exceeded. The attempt then fails. Other keys are ignored. The per-task budget can also be chosen from the Projects page or with `sads project budget`: that choice is kept by SADS and replaces this value, without changing the file |
| `max_parallel_tasks` | `1` | Tasks of this project that may run at once (1–16), within the scheduler's own limit |
| `instructions` | `""` | Added to every agent's system prompt for this project |

### A gate

| Field | Default | Meaning |
|---|---|---|
| `command` | required | argv list, or a string split like a shell would. Runs in the task's worktree, without a shell |
| `timeout_s` | `900` | Limit, 1–86400 s |
| `mandatory` | `true` | Mandatory gates run for every code task whose plan does not set `required_gates`, and always at mission verification before delivery. A non-mandatory gate runs only for tasks that list it in `required_gates` |
| `env` | `[]` | Variables given to the gate: `NAME` passes the host's variable; `NAME=env://X` or `NAME=secret://n` resolves a reference. Values are masked in the log |
| `docker_image` | none | Runs the gate in that image, with the worktree mounted at `/work` |
| `network` | `false` | For Docker gates: `false` runs the container with `--network none` |

Gates run in the order they are declared in this file, for tasks and at mission verification alike, so a gate can rely on an earlier one's output (for instance `configure`, then `build`, then `test`). Every gate runs even after a failure, so the report is complete. Gate names use lowercase letters, digits, `-` and `_`. The built-in secret scanner always runs in addition to your gates, and cannot be disabled. A project without any mandatory gate cannot receive code tasks: such a plan is refused.

#### What a gate can be

SADS needs no particular language or tool. A gate is **any command** that exits with code 0 when the work is acceptable and with another code when it is not; its output is kept as evidence. Use the commands your project already runs to build and test itself:

| Project | Typical gates |
|---|---|
| Python | `[uv, run, pytest, -q]`, `[uv, run, ruff, check, .]` |
| Node, React, Vue | `[npm, test]`, `[npm, run, lint]`, `[npm, run, build]` |
| C++ with CMake | `[cmake, -S, ., -B, build]`, `[cmake, --build, build, --config, Debug]`, `[ctest, --test-dir, build, -C, Debug]` |
| .NET | `[dotnet, build]`, `[dotnet, test]` |
| Java, Kotlin, Android | `[./gradlew, test]`, `[mvn, -q, verify]` |
| Rust | `[cargo, build]`, `[cargo, test]` |
| Go | `[go, vet, ./...]`, `[go, test, ./...]` |
| Plain HTML and CSS | A checker script of your own, such as the one in the [website example](configuration-example.md#3-create-the-project-repository-and-its-gate), or a tool such as `html-validate` |

`sads project scan <path>` proposes gates from the files it finds (`pyproject.toml`, `package.json`, `CMakeLists.txt`, `build.gradle`…), and the templates of `sads project init` come with theirs. Write a script of your own only when no existing tool checks what you care about.

---

### Starting from a template

`sads project init <path> --template <name>` creates the folder, makes it a git repository, writes a starting set of files including `.sads/project.yaml` and its gates, commits exactly those files with your git identity, and registers the project. It never overwrites a file. Shipped templates:

| Template | Gates | Write scopes |
|---|---|---|
| `static-web` | `site-check`: structure, accessibility basics, links and no CDN (`tools/check_site.py`, Python standard library only) | `frontend-engineer`: `site/**` |
| `python-package` | `unit` (`uv run pytest -q`), `lint` (`uv run ruff check .`), `types` (`uv run mypy`) | none |
| `cpp-cmake` | `configure` (`cmake -S . -B build`), `build` (`cmake --build build --config Debug`, compiler warnings are errors), `test` (`ctest --test-dir build -C Debug`; the tests use a small built-in runner, nothing to download) | none |

A template is a folder `templates/<name>/` of the SADS checkout: a `template.yaml` with a `description`, and a `files/` tree. Contents and paths can use `{{name}}`, `{{package}}` (the name as a Python identifier), `{{description}}` and `{{description_json}}` (quoted, for YAML and TOML). The rendered `.sads/project.yaml` is validated before anything is written.

---

## 4. Mission plan

`sads mission plan-auto <id>` proposes a plan. You can instead attach your own while the mission is still a draft: `sads mission plan <id> plan.yaml`.

```yaml
summary: Two pages, then a review.
tasks:
  - key: home
    role: frontend-engineer
    title: Home page
    spec: Write site/index.html ...
    acceptance_criteria: ["one h1", "site-check passes"]
  - key: review
    role: code-reviewer
    title: Final review
    kind: analysis
    depends_on: [home]
```

| Field | Default | Meaning |
|---|---|---|
| `summary` | `""` | Plan summary |
| `tasks[].key` | required | Short id, unique in the plan: lowercase letters, digits, `-`, `_` |
| `role` | required | One of the dispatchable roles (section 5) |
| `title` | required | 3–300 characters |
| `spec` | `""` | What to do: the body of the agent's task prompt |
| `acceptance_criteria` | `[]` | Listed in the task prompt |
| `kind` | `code` | `code`: must change the repository, then goes through gates, review and integration. `analysis`: produces a report only |
| `priority` | `100` | 0–1000. Among ready tasks, the higher priority runs first |
| `depends_on` | `[]` | Keys of tasks that must be done first. Cycles are refused |
| `required_capabilities` | `[]` | Extra model capabilities for this task |
| `required_gates` | all mandatory gates | Replaces the set of gates run for this task (declared gates only). Mandatory gates still run at mission verification |
| `max_attempts` | `3` | 1–10. After the last failed attempt, the task goes to `needs_human` |
| `timeout_s` | `3600` | Limit of one agent session for this task, 60–86400 s |

---

## 5. Roles: `agents/<role>.md`

There are 22 roles; 21 can receive tasks. The full list and what each one may do: [Agents, skills and prompts](agents.md#the-22-roles).

| Header field | Default | Meaning |
|---|---|---|
| `name` | required | Role id |
| `title`, `description` | required | Shown to the planner, which picks roles from their description |
| `tools` | `[read]` | `read`, `write`, `shell`, `web` |
| `write_scope` | `[]` | Globs where the role may write (projects can override with `write_scopes`) |
| `skills` | `[]` | Skills added to the prompt |
| `required_capabilities` | `[]` | Extra model capabilities. Tools add their own: `write` needs `edit_files`, `shell` needs `run_shell`, `web` needs `web_access` |
| `web` | `false` | Web access |
| `independent` | `false` | Must run on a model other than the author's |
| `produces` | `code` | `code` or `analysis` |
| `dispatchable` | `true` | `false`: never receives tasks |

The Markdown body is the role's system prompt.

---

## 6. Skills: `skills/<name>/SKILL.md`

| Header field | Meaning |
|---|---|
| `name` | Skill id, listed in roles' `skills:` |
| `description` | One line |

The Markdown body is added to the system prompt of every role that lists the skill, under `## Skill: <name>`.

---

## 7. Project knowledge: `.sads/knowledge/*.md`

- **What is indexed.** Markdown files committed on the project's **default branch** are indexed; drafts and other branches are not. The title is the first `# ` heading, or else the file name.
- **How agents use it.** Agents of this project receive up to three relevant entries (6000 characters at most). Agents of other projects never see them.
- **Shared knowledge.** It lives in `knowledge/global/` in the SADS checkout. A project lesson becomes shared knowledge only through an approved `sads knowledge promote <id>`.

| Command | Use |
|---|---|
| `sads knowledge reindex --project <name>` | Re-reads the committed files (`--project` omitted: the global knowledge) |
| `sads knowledge search "<words>" --project <name>` | What an agent of that project would find |
| `sads knowledge list --project <name>` | Lists the project's knowledge entries |

---

## 8. Command options

| Command | Options |
|---|---|
| `sads init` | none. Creates `SADS_HOME`, migrates the database, creates the token, indexes global knowledge. Safe to re-run |
| `sads up` | `--no-browser`, `--port`, `--max-concurrency N`, `--no-scheduler`, `--log-file file` (all output to a file). Starts only what is not running yet, then keeps it running: a service that stops is started again (it gives up after 6 stops in 10 minutes) |
| `sads project check [path]` | `--gate NAME` (repeatable; default: every mandatory gate), `--base REF` (what the secret scan compares with; default: where the branch left the default branch). Runs the secret scan and the gates as SADS does, in declared order, on the current checkout. Exit code 0 when all pass, 1 otherwise, 2 for a configuration error. Needs no SADS database: usable in CI |
| `sads provider resume <id>` | Ends a provider's pause now (for example once its account is topped up) and wakes the tasks waiting for it |
| `sads provider set <id>` | `--enable/--disable`, `--budget USD`, `--no-budget`, `--base-url URL`, `--command CMD`, `--timeout S`, `--key-ref env://VAR` or `--key` (asks for the key; OS keychain). `''` removes a value. Changes `providers.yaml` in place, keeps the previous file as `providers.yaml.bak`; no restart needed |
| `sads notify address <name>` | `--url-ref env://VAR` (or type the new address at the prompt). Keeps the webhook's events and projects |
| `sads queue add <project> [goal ...]` | `--file goals.txt` (one goal per paragraph). Also `sads queue list <project>`, `sads queue move <id> <place>` (1 starts next), `sads queue remove <id>` |
| `sads roadmap propose <project> <document>` | `--instructions "..."` (what to take into account, such as "phase 1 only"). The document is a path inside the repository. Then `sads roadmap show <id>`, `export <id> file.json`, `edit <id> file.json`, `approve <id>`, `reject <id> --reason` |
| `sads scheduler status`, `pause`, `resume`, `concurrency [N]` | Pause stops new work only; `concurrency` without N goes back to `SADS_MAX_CONCURRENCY`. Every scheduler obeys from its next tick |
| `sads open` | `--print` (print the one-time sign-in link instead of opening it) |
| `sads serve` | `--host`, `--port` (defaults: `SADS_API_HOST`, `SADS_API_PORT`), `--allow-remote` (required for a non-loopback address) |
| `sads run` | `--max-concurrency N` (default `SADS_MAX_CONCURRENCY`), `--retry-base-seconds S` (default 30: first retry delay, doubled at each attempt, at most 30 minutes) |
| `sads project add <path>` | `--config file.yaml` (use this configuration), `--write-config` (write it into the repository), `--accept-proposal` (use the scan's proposal) |
| `sads project budget <project>` | Without option: shows the per-task budget in force and where it comes from. `--usd N` (a limit, above 0 and up to 1000), `--unlimited` (no limit), `--from-file` (the value of `.sads/project.yaml` again). Kept by SADS, recorded in the audit log; the repository is not changed. Used from the next agent session |
| `sads project init <path>` | `--template name` (required; `sads project templates` lists them), `--name`, `--description`, `--no-commit`, `--no-register` |
| `sads doctor`, `sads down`, `sads service install/uninstall/status` | none |
| `sads backup create` | `--output file.zip` |
| `sads backup restore <file>` | `--force` (move existing data aside first) |
| `sads metrics` | `--days N` (1–365, default 7) |
| Decision commands (`mission approve`, `approval approve/reject`, `task cancel/requeue`, `mission cancel`) | `--reason "..."`, recorded in the audit log |

Every command has `--help`.

### Fixed limits (not configurable)

| Limit | Value |
|---|---|
| Agent session for a task | `timeout_s` of the task (default 1 hour), 60 turns |
| Review session | At most 30 minutes, 40 turns |
| Planning session | 30 minutes, 40 turns; one retry with the error as feedback |
| Scheduler lease | 60 s, renewed every 20 s; a scheduler is reported down after 60 s without a heartbeat |
| Pause of a rate-limited provider (circuit breaker) | Automatic, then the provider is tried again |
| Knowledge in a prompt | 3 entries, 6000 characters |
| Sign-in link (`sads up`, `sads open`) | Valid 60 s, usable once |
| Result preview link | Valid 15 minutes, for one commit; files up to 10 MB; scripts never run |
| `sads up` | Waits up to 180 s for the API to answer |
| `sads down`, Ctrl+C on `sads up` | 30 s for the scheduler to finish its current step, then the processes are terminated |
| `sads doctor` | Warns at 80 % of a daily budget, fails at 100 %; reports an active task unchanged for 2 hours |
| Start at logon on Windows | The scheduled task's command is at most 261 characters: a very long `SADS_HOME` path is refused |

---

## 9. Dashboard

| Setting | Where |
|---|---|
| Token | Asked at sign-in, unless you open the dashboard with `sads up` or `sads open` (one-time link). Kept in the browser tab's session storage, and forgotten when the tab closes |
| Language | English/Français list at the bottom of the side menu. It is remembered in the browser; the default follows the browser's language |
| Address | Set by `sads serve` (section 1) |
| Notifications | Settings page: desktop notifications (plans to review, approvals, blocked tasks, finished missions, a provider out of credit, a reached budget) while the tab is in the background. Remembered in the browser; the browser asks for permission once |

What you can change from the dashboard while SADS runs, with the matching command:

| Change | Dashboard | Command | Stored in |
|---|---|---|---|
| Pause the scheduler (nothing new starts; work in progress finishes its step), resume it | Scheduler card on the Overview or Settings | `sads scheduler pause`, `sads scheduler resume` | Events `scheduler.paused` / `scheduler.resumed` in the database: every scheduler process obeys on its next tick, and a restart keeps it |
| Tasks run at once (1 to 16), or back to `SADS_MAX_CONCURRENCY` | Scheduler card: − and + | `sads scheduler concurrency [N]` | Event `scheduler.concurrency` |
| Start a scheduler when none runs (after `sads up --no-scheduler` or `sads serve`) | Scheduler card: **Start the scheduler** | `sads run` | A child process of the API, output in `SADS_HOME/logs/scheduler.log` |
| A project's per-task budget: an amount, no limit, or the value of `.sads/project.yaml` | Projects page: **Budget per task** column | `sads project budget <project> --usd N`, `--unlimited`, `--from-file` | SADS's database (not the project's repository), event `project.budget_changed` and the audit log. Used from the next agent session |
| Switch a provider on or off, set or remove its daily budget | Providers page | `sads provider set <id> --enable/--disable`, `--budget N`, `--no-budget` | `providers.yaml`, rewritten in place (comments are not kept; the previous file is `providers.yaml.bak`). A running scheduler picks it up at its next routing, without restarting |
| A provider's API address, command, timeout, data location, description and key | Providers page: **Edit** | `sads provider set <id> --base-url`, `--command`, `--timeout`, `--key-ref`, `--key` | `providers.yaml`. A key typed in the page or at the `--key` prompt goes to the OS keychain as `secret://provider-<id>`, never to the file, and is never shown again. Moving the key elsewhere, or removing the provider, deletes the one SADS kept |
| Add, change or remove a model (capabilities, rank, prices, limits) | Providers page: **Add a model**, **Edit**, **Remove** | Edit the file | `providers.yaml`. The last model of a provider cannot be removed: remove the provider |
| Add or remove a provider (OpenAI-compatible API, Anthropic, Gemini, Claude Code) | Providers page: **Add a provider**, **Remove** | Edit the file, or `sads provider init-claude` | `providers.yaml`. Removing a provider also removes it from `routing.preferences` and `routing.role_overrides`; its past runs and costs stay |
| Routing: strategy, preferred providers or models, verified models only | Providers page: **How SADS chooses a model** | Edit the file | `providers.yaml`, `routing` |
| End a provider's pause | Providers page or Overview: **Resume now** | `sads provider resume <id>` | Event `provider.resumed` |
| Add, test, switch off or remove a webhook; the language of its messages | Settings: **Team notifications** | `sads notify add`, `test`, `enable`, `disable`, `remove` | `notifications.yaml` (previous file: `notifications.yaml.bak`); addresses in the OS keychain |
| Change where a webhook posts, keeping its events and projects | Settings: **Change address** | `sads notify address <name> [--url-ref env://VAR]` | The new address replaces the old one in the keychain |

What stays in the files only: project gates and instructions (`.sads/project.yaml`, reviewed and versioned with the code), and the rarely changed provider fields (`headers`, `command_template`, `extra_args`, `inherit_env`, `max_tokens_param`, `max_retries`, `routing.role_overrides`). An `external_cli` provider is declared in the file, because it needs a `command_template`.

---

## 10. Team notifications: `notifications.yaml`

SADS can post a short message to a team chat (Slack, Microsoft Teams, Discord) or to any program when something needs a person, a mission ends, or work stops. The scheduler (`sads run`) sends them: when no scheduler runs, nothing is sent. Add webhooks from **Settings → Team notifications**, or with `sads notify add`.

```yaml
language: en                          # en or fr: the language of the messages
dashboard_url: https://sads.example   # links in the messages start here (default: http://<SADS_API_HOST>:<SADS_API_PORT>)
webhooks:
  - name: team                        # lowercase letters, digits, - and _
    kind: slack                       # slack, teams, discord or json
    url: secret://webhook-team        # a reference, never the address itself
    events: [needs_you, finished, problems]
    projects: []                      # project names or ids; empty: every project
    enabled: true
  - name: ci-bot
    kind: json
    url: env://SADS_CI_HOOK
    events: [mission.delivered, task.failed]
    signing_key: secret://ci-bot-key  # json only: signs each body with HMAC-SHA256
```

**Why a reference.** Whoever has a webhook address can post to the channel, so the address is a secret. `url` is `secret://name` (OS keychain) or `env://VAR`, as for provider keys. An address typed in the dashboard, or at the prompt of `sads notify add`, goes to the keychain as `webhook-<name>`, and removing the webhook deletes it. The address must start with `https://`; `http://` is accepted only for this machine (a local relay).

**What is sent.** A title, one sentence, the project name and a link to the dashboard. Mission goals and task titles are shortened to 200 characters. Transcripts, diffs, tool output and error text are never sent.

| Group | Kinds of notice |
|---|---|
| `needs_you` | `mission.plan_ready` (a plan waits for approval), `approval.requested`, `task.needs_human`, `roadmap.proposed` (missions proposed from a specification) |
| `finished` | `mission.completed`, `mission.failed`, `mission.delivered`, `mission.cancelled`, `mission.planning_failed` |
| `problems` | `task.failed`, `provider.paused` (out of credit, usage limit, outage…), `budget.reached`, `roadmap.failed`, `alert.firing` and `alert.resolved` (Prometheus alerts passed on by an Alertmanager: [Observability](observability.md#alerts-to-your-team)) |

`events` takes groups, kinds, or both. The default is the three groups.

**Formats.** `slack`: an Incoming Webhook. `teams`: a Teams workflow ("Post to a channel when a webhook request is received"), which takes an Adaptive Card. `discord`: a channel webhook; mentions are disabled. `json`: any HTTPS endpoint receives:

```json
{"kind": "mission.delivered", "seq": 812, "ts": "2026-12-21T09:30:00+00:00",
 "project_id": "…", "project": "my-app", "title": "Mission delivered",
 "text": "Add CSV export (to main, commit 3f2a9c1e0b)",
 "link": "https://sads.example/#/missions/…", "mission_id": "…"}
```

with the headers `X-SADS-Event: <kind>` and, when `signing_key` is set, `X-SADS-Signature: sha256=<hex>`: the HMAC-SHA256 of the exact body with that key.

**Delivery rules.**

| Rule | Value |
|---|---|
| How often the scheduler looks for new events | Every 10 seconds |
| A new webhook | Starts at the newest event: it never receives the history |
| Retries | 3 attempts for network errors, HTTP 429 (honouring `Retry-After` up to 30 s) and 5xx. A 4xx is not retried |
| A notice that still fails | Kept and sent again after 1 min, 5 min, 15 min, 1 h, 3 h and 6 h; given up after the last try or 24 hours. Each failure shows on the Settings page and in `sads notify list` (with the number of notices waiting), and is recorded as a `notify.failed` event without the address: its `retry_at` is the next try, `null` once SADS gives up. A receiver that answered too late may get a notice twice |
| A webhook switched off | Its waiting notices are kept for 24 hours, then given up; removing it drops them |
| Missing address (`env://` not set, keychain entry gone) | Nothing is sent and the events wait, up to 24 hours |
| Events older than 24 hours | Skipped (for example after the machine was off) |
| More than 20 notices at once for one webhook | 19 are sent, then one "N more notices" |

Commands: `sads notify list`, `sads notify add <name> --kind slack [--url-ref env://VAR] [--event needs_you ...] [--project my-app]`, `sads notify test <name>`, `sads notify address <name> [--url-ref env://VAR]`, `sads notify enable|disable <name>`, `sads notify remove <name>`.

---

## 11. Docker

The image sets `SADS_HOME=/data` and `SADS_API_HOST=0.0.0.0`; the API port is still `SADS_API_PORT` (8765).

| Setting | Where |
|---|---|
| Provider keys | `environment:` of the `api` and `scheduler` services, referenced as `env://VAR` in `providers.yaml`. Never in the compose file itself |
| `providers.yaml` | `/data/config/providers.yaml` in the volume |
| Repositories | Mounted at `/repos` (`./repos` next to `compose.yaml`) |
| Published port | `127.0.0.1:8765` by default in `compose.yaml` |

See [Installation](installation.md#option-b-docker).
