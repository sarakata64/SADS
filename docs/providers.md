# Configuring providers (`providers.yaml`)

`providers.yaml` tells SADS which AI models it may use, and in which order of preference. Agents never pick a model themselves: SADS's router does, using only what this file declares.

| | |
|---|---|
| Location | `<SADS_HOME>/config/providers.yaml`. That is `%LOCALAPPDATA%\SADS\config\providers.yaml` on Windows and `~/.local/share/sads/config/providers.yaml` on Linux |
| Scope | This machine only. Never commit it to a repository |
| Starting point | `sads provider init-claude` writes a Claude Code entry; the dashboard's **Providers** page adds others; `configs/providers.example.yaml` shows every provider type |
| Check | `sads provider list`, then `sads provider test <provider> --model <model>` |

**When changes apply.** From the next task, without restarting anything: the API and one-off commands read the file on every use, and the scheduler (`sads run`) reads it again when it changes. If the new file is not valid, the scheduler keeps the last valid one and `sads provider list` says what is wrong.

**From the dashboard.** The **Providers** page edits this file for you: a provider's switch, budget, address, command, timeout, data location and key; its models (capabilities, rank, limits, prices); new providers; and the `routing` section. A key typed there goes to the OS keychain as `secret://provider-<id>`, never to the file. The previous file is kept as `providers.yaml.bak`; comments are not kept. `headers`, `command_template`, `extra_args`, `inherit_env`, `max_tokens_param`, `max_retries` and `role_overrides` are edited in the file.

## An annotated example

This configuration lets Claude Code write code with `sonnet` and review it with `haiku`, under a $3 daily cap:

```yaml
providers:
  claude:                          # provider id, used in project.yaml (allowed_providers)
    type: claude_code              # how SADS talks to the model
    description: Claude Code CLI installed on this machine
    command: claude                # program to start (on PATH, or a full path)
    daily_budget_usd: 3.0          # this provider is no longer chosen once $3 is spent today
    models:
      sonnet:                      # passed as is to `claude --model`
        capabilities: [long_context]
        rank: 10                   # lower = preferred: sonnet writes the code
      haiku:
        rank: 20                   # second choice: reviews sonnet's work
      # opus:                      # commented out = never used
      #   capabilities: [long_context]
      #   rank: 5
```

With this file, a mission on a project that allows `claude` is routed like this:

| Who | Model | Why |
|---|---|---|
| Planning (`project-manager`) | sonnet | Best rank; it has `structured_output`, which the role requires |
| Code (`frontend-engineer`, `backend-engineer`, …) | sonnet | Best rank |
| Review (`code-reviewer`) | haiku | The reviewer takes the first eligible model that did not write the code |

If you swap the ranks, haiku writes (cheaper, weaker) and sonnet reviews. A model not listed under `models` is never used.

## Provider fields

| Field | Default | Meaning |
|---|---|---|
| `type` | required | `claude_code`, `openai_compat`, `anthropic`, `gemini` or `external_cli`  (see below) |
| `enabled` | `true` | `false` keeps the entry but never routes to it |
| `description` | `""` | Free text shown on the dashboard's Providers page |
| `data_location` | `cloud` | Where your code goes: `cloud` (a third party), `self_hosted` (infrastructure you control), `local` (this machine). See [data classification](#data-location-and-project-classification) |
| `command` | — | Program for `claude_code` |
| `command_template` | — | argv for `external_cli`; must contain `{prompt}` or `{prompt_file}` |
| `extra_args` | `[]` | Extra arguments appended to the CLI's command line |
| `base_url` | — | API address; required for `openai_compat` (for example `http://127.0.0.1:11434/v1` for Ollama) |
| `api_key` | none | A **reference**, never the key: `env://VAR` (environment variable) or `secret://name` (OS keychain, stored with `sads secret set name`). A literal key is rejected when the file is loaded |
| `headers` | `{}` | Extra HTTP headers (no secrets) |
| `inherit_env` | `[]` | Environment variables passed to the agent process (for CLIs that need their own key) |
| `max_tokens_param` | `max_tokens` | Set `max_completion_tokens` for APIs that require it (recent OpenAI models) |
| `timeout_s` | `600` | Limit for one request to the model (5 to 86400 s) |
| `max_retries` | `2` | Retries of one request after a transient error |
| `daily_budget_usd` | none | Daily spending cap for this provider (see [Budgets](#budgets)) |
| `models` | required | At least one model (see below) |

The provider id (`claude` above) must be lowercase letters, digits, `-` or `_`.

### Provider types

| Type | What it is | Who executes the agent's actions |
|---|---|---|
| `claude_code` | The `claude` CLI installed on the machine | Claude Code, with SADS's PreToolUse hook checking every action. Never started with `bypassPermissions` |
| `openai_compat` | Any OpenAI-compatible API: OpenAI, Azure gateways, Ollama, LM Studio, vLLM, llama.cpp server, OpenRouter, Mistral, Groq… | SADS itself (`sads_agent` loop): the model proposes, SADS checks and executes |
| `anthropic` | The Anthropic Messages API | SADS itself |
| `gemini` | The Google Gemini API | SADS itself |
| `external_cli` | Another coding-agent CLI (for example aider) | The CLI. Control is reduced: SADS can only check the changed paths after the run |

For the three API types, a model can act as an agent only if it declares `tool_use`. Without it, it is only used for roles that just answer, never for roles that write.

## Model fields

| Field | Default | Meaning |
|---|---|---|
| `rank` | `100` | Preference: **lower is preferred**. Only the order matters (10 before 20) |
| `capabilities` | `[]` | What the model can do (list below). The router skips a model that lacks any capability the role requires |
| `context_window` | none | Context size in tokens (informational) |
| `max_output_tokens` | `8192` | Output limit per request (API types) |
| `pricing` | none | `{input_per_mtok, output_per_mtok}` in dollars per million tokens: used for cost estimates and the `cost` strategy |

### Capabilities

`edit_files`, `run_shell`, `tool_use`, `web_access`, `long_context`, `vision`, `structured_output`, `resumable_session`, `subagents`.

You declare what the model can do; the runtime adds what it provides:
- **`claude_code`** adds `edit_files`, `run_shell`, `tool_use`, `structured_output`, `resumable_session`, `subagents` and `web_access`. That is why `sads provider list` shows more capabilities than the file declares.
- **`external_cli`** adds `edit_files` and `run_shell`.
- **A model of an API type that declares `tool_use`** gets `edit_files`, `run_shell` and `resumable_session` from SADS's agent loop.

Roles state what they need in their definition (`agents/<role>.md`, `required_capabilities`). For example:
- `project-manager` and `code-reviewer` need `structured_output`, because they must answer in JSON;
- a role that writes needs an agent runtime.

## How SADS chooses a model

For each agent session, the router follows these steps:

1. **Lists every model of every provider, then drops those that:**
   - belong to a provider that is disabled;
   - belong to a provider not in the project's `allowed_providers`;
   - belong to a provider not allowed by the project's classification;
   - belong to a provider that has reached its daily budget;
   - belong to a provider that is paused (out of credit, usage limit, repeated rate-limit errors);
   - lack a capability the role requires;
   - cannot act as an agent when the role must;
   - have not passed `sads provider test`, when `require_verified` is on.
2. **Orders the rest:**
   - first by your `routing.preferences`;
   - then by the strategy (default `quality`: `rank`, then local before self-hosted before cloud).
3. **Applies `routing.role_overrides`**, which pins a role to a provider or model when that one is eligible.
4. **Starts the first candidate.**
   - A **reviewer** takes the first candidate that did not write the code, and falls back to the same model only if nothing else is eligible; the review is then marked not independent.
   - An **interrupted task** resumes on the model it was using, if that model is still eligible.

`sads task show <id>` and the dashboard record which provider and model each run used. When no model is eligible, the task's error lists every model and the reason it was rejected.

### The `routing` section (optional)

```yaml
routing:
  strategy: quality          # quality | cost | local-first
  preferences: []            # e.g. [claude/sonnet, ollama]: these come first, in this order
  role_overrides: {}         # e.g. {code-reviewer: claude/haiku, documentation-agent: ollama}
  require_verified: false    # true: only models that passed 'sads provider test'
```

| Strategy | Order |
|---|---|
| `quality` | `rank`, then local → self-hosted → cloud |
| `cost` | Cheapest by `pricing` (models without pricing come last), then `rank` |
| `local-first` | local → self-hosted → cloud, then `rank` |

## Budgets

`daily_budget_usd` caps what one provider may spend per day (UTC). Before each agent session, SADS adds up the cost estimates of that provider's runs of the day. Once the cap is reached, the provider is no longer chosen.

- The check happens **before** a session starts: a session already running can go slightly past the cap.
- If no other provider is eligible, the next tasks wait for the next day (UTC) without using an attempt, and a `budget.reached` event is recorded once per provider and day. To go on earlier, raise the cap on the Providers page or with `sads provider set <id> --budget N`: waiting tasks pick it up at their next try. A task already in `needs_human` goes back with `sads task requeue <id>`.
- **Where costs come from.** With `claude_code`, costs are the CLI's own estimates; with a Claude subscription they are not an invoice. With API types, costs come from `pricing`; without `pricing`, they count as zero and the cap never triggers.

The Costs page shows spending per provider, model, project and mission.

## Data location and project classification

Each project has a `classification` in its `.sads/project.yaml`. It restricts which `data_location` may receive its code:

| Project classification | Allowed providers |
|---|---|
| `public`, `internal` | any |
| `confidential` | `self_hosted` or `local` |
| `local-only` | `local` only |

`allowed_providers: [claude]` in a project restricts it further, to the listed provider ids.

## Examples

**A local model with Ollama** (free, offline). Pull the model first (`ollama pull qwen2.5-coder:7b`).

```yaml
  ollama:
    type: openai_compat
    base_url: http://127.0.0.1:11434/v1
    data_location: local
    timeout_s: 1800              # local models are slow
    models:
      qwen2.5-coder:7b:
        capabilities: [tool_use]
        rank: 30
```

Small local models complete tasks less reliably than large hosted ones. Gates and review still decide what is accepted, and they apply to every model.

**OpenAI**, with the key in an environment variable:

```yaml
  openai:
    type: openai_compat
    base_url: https://api.openai.com/v1
    api_key: env://OPENAI_API_KEY
    max_tokens_param: max_completion_tokens
    daily_budget_usd: 10
    models:
      gpt-4.1:
        capabilities: [tool_use, structured_output, long_context]
        pricing: {input_per_mtok: 2.0, output_per_mtok: 8.0}
        rank: 30
```

**The Anthropic API**, with the key in the OS keychain (`sads secret set anthropic`):

```yaml
  anthropic-api:
    type: anthropic
    api_key: secret://anthropic
    models:
      claude-sonnet-5-5:
        capabilities: [tool_use, structured_output, long_context]
        pricing: {input_per_mtok: 3.0, output_per_mtok: 15.0}
        rank: 20
```

Model ids and prices in these examples are illustrations: use those your provider publishes.

**Mixing providers.** Claude writes, the local model writes the documentation:

```yaml
routing:
  role_overrides:
    documentation-agent: ollama
```

## Troubleshooting

| Symptom | Check |
|---|---|
| `sads provider list` fails | YAML syntax, an unknown field (fields are strict), a literal `api_key`, a missing `base_url` for `openai_compat` |
| A task fails with "no provider satisfies this task" | The error lists each model and why it was rejected: missing capability, `allowed_providers`, classification, budget, provider disabled |
| A change to the file has no effect on tasks | `sads provider list`: if the new file is not valid, the scheduler keeps using the last valid one |
| The review is marked "not independent" | Only one eligible model: declare a second model or provider |
| `sads provider test` fails | For `claude_code`: is `claude` on PATH and logged in? For APIs: the URL, the key reference (`echo $env:VAR`, `sads secret set`), and the model id |
