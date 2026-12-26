# SADS user guide

SADS turns a goal ("add CSV export to the reports page") into a plan of tasks, has AI agents do them in isolated Git worktrees, checks every result with your own quality gates and an independent review, and only changes your main branch once you approve.

This guide assumes SADS is installed ([Installation](installation.md)), the API and scheduler are running (`sads serve`, `sads run`), and at least one provider is declared and tested.

Everything below can be done from the dashboard (<http://127.0.0.1:8765>), the CLI, or the [HTTP API](api.md). They act on the same data. On the dashboard, the **Start** page guides you through a first mission: it checks that a provider and the scheduler are ready, lets you pick a project, and turns your goal into a proposed plan.

## Concepts

| Term | Meaning |
|---|---|
| **Project** | A Git repository registered with SADS, with its configuration in `.sads/project.yaml` |
| **Mission** | A goal for one project. It is planned into tasks, run, verified, then delivered |
| **Task** | One unit of work for one role, such as "Add the export endpoint" for `backend-engineer`. It may depend on other tasks |
| **Role** | One of 22 agent definitions in `agents/`: what the agent does, which tools it may use, where it may write |
| **Run** | One agent session on a task (or a planning or review session). A task may need several runs |
| **Gate** | A command from `project.yaml` (tests, linter, type checker, build) that must pass on the agent's commit |
| **Approval** | A decision only a human can take: plan, delivery, a destructive command, a knowledge promotion |

## 1. Configure a project

`sads project scan <path>` inspects a repository without changing it. It detects the stacks and proposes a configuration. `sads project add <path>` registers the repository:
- with `--accept-proposal`, SADS uses the proposed configuration as is;
- with `--config file.yaml`, it uses the configuration you reviewed;
- with nothing, it uses the `.sads/project.yaml` already committed in the repository.

```yaml
version: 1
name: shop
description: Online shop backend
classification: internal        # public | internal | confidential | local-only
default_branch: main
protected_branches: [main]
gates:
  unit:
    command: [uv, run, pytest, -q]
    timeout_s: 900
  lint:
    command: [uv, run, ruff, check, .]
  types:
    command: [uv, run, mypy]
    mandatory: true             # default: every task must pass it
  e2e:
    command: [npm, run, test:e2e]
    docker_image: node:22       # run in a container
    network: false              # container without network (the default)
write_scopes:                   # optional: narrow where a role may write
  frontend-engineer: ["web/**"]
allowed_providers: [claude, local-llama]   # optional
max_parallel_tasks: 2
instructions: |
  Use the repository's existing patterns. Money is in integer cents.
```

- **Gates are the contract.** A task is done only when every mandatory gate passes on its exact commit. A gate whose tool is missing is `skipped`, never counted as passed. SADS also runs a built-in secret scanner on every change.
- **Classification limits providers.** Confidential projects only use `self_hosted` or `local` providers, and `local-only` projects only `local` ones.
- **Changes take effect on reload.** After editing `project.yaml`, run `sads project add` again or reload the project (`POST /api/v1/projects/{name}/reload`).

## 2. Create and plan a mission

```sh
sads mission create shop "Add CSV export to the monthly sales report, with tests"
sads mission plan-auto <mission-id>
```

`plan-auto` runs the Project Manager role read-only. It proposes tasks, their roles, acceptance criteria and dependencies. You can also write the plan yourself (`sads mission plan <id> plan.yaml`), in the same format as the plan shown by `sads mission show <id>`.

Read the plan. On the dashboard you can edit it before approving: change a task's title, instructions, role, kind or prerequisites, remove a task or add one. The edited plan is checked like any plan (`PUT /missions/{id}/plan`). Then approve it:

```sh
sads mission approve <mission-id>
```

Nothing runs before this approval.

### Several missions in a row: the queue

A big project is several missions, one after another: each one starts from the result of the one before, once you have delivered it. Instead of creating them one by one, put them in the project's **mission queue** (**Start** page, tab **Several missions, one after another**, or the command line):

```sh
sads queue add shop "Write the design documents" "Build the catalogue API"
sads queue list shop
```

While the scheduler runs (`sads up`), SADS starts the first goal as soon as the project has no open mission, and the Project Manager plans it. You approve the plan, the agents work, you verify and deliver; then the next one starts on its own. A mission that fails, or that you leave undelivered, holds the queue until you deliver or cancel it. Pausing the scheduler pauses the queue too.

**From a specification.** If the repository holds a specification (a brief, a backlog, `docs/SPEC.md`), let the Project Manager propose the missions it calls for:

```sh
sads roadmap propose shop docs/SPEC.md --instructions "phase 1 only"
```

It reads the document read-only and proposes an ordered list: a title and a goal that stands on its own for each mission, following the phases the document asks for. Review it in the same tab (change titles and goals, reorder or remove missions) or with `sads roadmap export` / `edit`, then approve it: the missions join the end of the queue. Approving a roadmap starts no agent work by itself; every mission's plan and delivery still need your approval.

## 3. What happens while it runs

For each task whose prerequisites are done, the scheduler takes these steps:

1. **Dispatch.** The router picks a provider and model that satisfy the role's needs, the project's classification and the budgets. SADS prepares the task's own worktree and branch (`sads/<task>-<slug>`), then starts the agent. Every tool call goes through the SADS policy: the agent cannot write outside its scope, push, change git configuration, read secrets or leave the worktree.
2. **Commit.** SADS commits what the agent changed and checks every changed path against the role's write scope.
3. **Gates.** SADS runs the project's gates on that commit and stores their logs as evidence.
4. **Review.** A `code-reviewer` agent, on a different model when one is available, reviews the diff read-only. A blocking finding fails the attempt.
5. **Integration.** The task branch is merged into the mission's integration branch (`sads/integration/...`). Conflicts are handed back to an agent to resolve, then gated again.

**When an attempt fails** (a gate, a blocking review finding, a scope violation), the task is retried. The failure evidence goes into the next prompt. After its last attempt the task goes to `needs_human`: read its last error, then requeue it (`sads task requeue <id>`) or cancel it.

**If the scheduler stops or crashes,** `sads up` starts it again by itself; otherwise use **Start the scheduler** on the Overview, or `sads up`. Interrupted tasks are recovered, and agents resume their session where possible.

**Steer it from the dashboard.** The Scheduler card (Overview and Settings) shows whether it runs, how many task slots are in use, and lets you pause it (work in progress finishes, nothing new starts), resume it, and change how many tasks run at once. On the Providers page you switch a provider on or off, set its daily budget, change its address, timeout and key, add or edit its models, add a new provider (an OpenAI-compatible API such as OpenRouter or Ollama, Anthropic, Gemini, Claude Code) and choose how SADS picks a model. Everything applies from the next task, without restarting; a key typed there goes to the computer's keychain.

Follow progress on the dashboard's Missions, Task and Runs pages, which update live. A mission page shows a progress bar, the plan as a dependency graph (each node is a task, tinted by its state, and pulsing while an agent works on it) and every agent session of the mission on a timeline. A task page shows the agent at work live while it runs. The Overview shows the key figures with their trend over the last day or week, a live timeline of agent sessions (hover a bar for its model, duration, outcome and cost), runs per hour over the last 24 hours by outcome, tasks by state, and the latest events written as sentences. Turn on desktop notifications in Settings to hear about plans to review, approvals and blocked tasks while the tab is in the background. From the CLI, use `sads mission show <id>`, `sads task list --mission <id>` and `sads task show <id>`.

## 4. Verify and deliver

When every task is done, the mission is `completed`. Your main branch has not changed yet. On the mission page, **Preview the result** opens the files of the integration commit in a new tab (a signed link, valid 15 minutes; pages are shown without running their scripts), so you can look at a website before delivering it.

```sh
sads mission verify <mission-id>     # runs every gate again on the integration commit
sads mission deliver <mission-id>    # creates an approval request for that exact commit
sads approval list
sads approval approve <approval-id>  # or use the Approvals page, which shows the diff
sads mission deliver <mission-id>    # fast-forwards main to the approved commit
```

Delivery is refused in four cases:
- the gates have not passed on the integration commit;
- the approval names a different commit, because the integration branch moved since;
- `main` has moved since the mission started;
- your checkout of `main` has uncommitted changes.

SADS never pushes. Push `main` yourself when you are satisfied.

## 5. Approvals

| Kind | Raised when |
|---|---|
| `merge_protected` | A mission is delivered to a protected branch |
| `destructive_command` | An agent needed a command the policy allows only with approval (hard reset, checkout of a protected branch). The approval covers that exact command, for that task |
| `secret_access` | An agent's command names a secret file |
| `knowledge_promote` | Someone asks to share a project lesson with all projects |

Approvals are listed on the dashboard and by `sads approval list`. Every decision is written to the audit chain with who decided and why (`--reason`). Agents can never approve anything.

## 6. Knowledge

SADS gives agents relevant knowledge from three sources:

- **Project knowledge.** Markdown files committed under `.sads/knowledge/` on the default branch. Edit them in the repository and run `sads knowledge reindex --project <name>`.
- **Lessons.** When a task succeeds after a failure, SADS records what went wrong and what fixed it, for that project only. You can edit lessons on the Knowledge page.
- **Shared knowledge.** Entries in `knowledge/global/`, plus lessons promoted with an approval (`sads knowledge promote <id>`).

A project never sees another project's knowledge. `sads knowledge search "<words>" --project <name>` shows what an agent of that project would get.

## 7. Monitoring and costs

| Where | What it shows |
|---|---|
| `sads metrics` or the Monitoring page | Success rates and durations by role and model, gate pass rates, queue depth, scheduler status |
| The Charts page | Runs, agents at work, durations, cost, tokens, gates and tasks over a period you choose; drag to zoom. **Copy link** shares the same view. Prometheus, Grafana and alerts to your team: [Charts, Prometheus and Grafana](observability.md) |
| The Costs page | Token use and cost estimates per provider, model, project and mission. Each provider can have a daily budget (`daily_budget_usd`); when it is reached, tasks that need that provider wait for the next day (UTC) without losing attempts |
| `sads health`, or `/api/v1/health` with your token | The installation's state |
| `sads audit verify` | Checks the whole audit chain; exit code 2 if a record was altered |

### When a provider runs out of credit, or the machine stops

Some failures are not the task's fault. SADS then waits instead of spending the task's attempts (3 by default):

| What happens | What SADS does | What you do |
|---|---|---|
| No credit or quota left on the provider's account | Pauses the provider and checks again every 15 minutes. A banner on the Overview and Providers pages says so, and a desktop notification if you turned them on | Top up the account, then **Resume now** (or `sads provider resume <id>`) |
| Usage limit of a subscription reached | Waits until the reset time when the provider gives it, otherwise 15 minutes | Nothing, or **Resume now** |
| Rate limit, outage, network down | Short pause (2 to 5 minutes), then tries again | Nothing |
| Daily budget reached (`daily_budget_usd`) | Tasks wait for the next day (UTC) | Raise the budget on the Providers page (or `sads provider set <id> --budget N`): it applies at once. Or wait |
| SADS stopped, the PC restarted or went to sleep | The interrupted task starts again and resumes the agent's session when it can. Up to 3 interruptions per task do not count as attempts | Nothing. With `sads up`, a scheduler that stops is started again |

If another provider in `providers.yaml` can do the work, SADS uses it during the pause. `sads doctor` lists every pause with what to do.

### Tell the team in its chat

On **Settings → Team notifications**, add a webhook: a name, the service (Slack, Microsoft Teams, Discord, or another program as JSON), the webhook address the service gave you, and what it should receive: **Needs you** (a plan or an approval waits, a task asks for help), **Finished** (a mission completed, failed, was delivered or cancelled), **Problems** (a task failed, a provider paused, a budget was reached). **Send a test** checks it at once. The address is kept in the computer's keychain and is never shown again; **Change address** replaces it. A message that cannot be delivered is tried again for up to a day. The scheduler posts the messages within about 10 seconds; each says what happened and links to the page in the dashboard. Details: [Configuration, section 10](configuration.md#10-team-notifications-notificationsyaml).

## 8. Day-to-day commands

| Task | Command |
|---|---|
| Start everything and open the dashboard | `sads up` (Ctrl+C stops it), or `sads service install` to start it at each logon |
| Open the dashboard signed in | `sads open` |
| Find what blocks progress | `sads doctor` |
| Run a project's gates yourself, or in CI | `sads project check <path>` |
| Use a provider again after topping it up | `sads provider resume <id>` |
| Post to a team chat | `sads notify add team --kind slack`, then `sads notify test team` |
| Start a new project | `sads project init <path> --template static-web` (`sads project templates` lists them) |
| Queue missions to run one after another | `sads queue add <project> "<goal>" ...`, `sads queue list <project>` |
| Propose the missions of a specification | `sads roadmap propose <project> docs/SPEC.md`, then `sads roadmap approve <id>` |
| List projects, missions, tasks | `sads project list`, `sads mission list`, `sads task list` |
| Cancel | `sads mission cancel <id>`, `sads task cancel <id>` |
| Retry a stuck task | `sads task requeue <id> --reason "..."` |
| Show the API token | `sads token show` |
| Store a provider key | Providers page: **Edit**, then **type a key**. Or `sads provider set <id> --key`, or `sads secret set <name>` and `secret://<name>` in `providers.yaml` |
| Back up | `sads backup create` (see [Operations](operations.md)) |

Every command has `--help`.
