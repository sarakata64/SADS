# Installing SADS

SADS runs on Windows 11 and Linux, either from a source checkout installed with a script, or in Docker. Both setups store their data in `SADS_HOME`, outside the source tree.

## Requirements

| Tool | Version | Used for |
|---|---|---|
| Git | 2.40+ | Projects, worktrees, integration branches |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | recent | Installs Python 3.12 and SADS's dependencies |
| Node.js | 22+ | Building the dashboard (optional: the CLI and API work without it) |
| At least one LLM provider | | See [Providers](#3-declare-your-providers) |
| Docker | optional | Running gates in containers, or running SADS itself in a container |

The install scripts check these requirements. They never install them for you.

## Option A: install script

```powershell
# Windows (PowerShell)
git clone https://github.com/sarakata64/SADS.git
cd SADS
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

```sh
# Linux
git clone https://github.com/sarakata64/SADS.git
cd SADS
sh scripts/install.sh
```

The script does four things (five with `-Service` / `--service`):

1. It checks for Git and uv, and for Node 22+ to build the dashboard.
2. It installs the `sads` command as a uv tool, in editable mode, so the checkout you cloned is the installation. Python 3.12 is provided by uv.
3. It builds the dashboard into `dashboard/dist`. Use `-NoDashboard` / `--no-dashboard` to skip this step; without Node it is skipped automatically, with a message.
4. It runs `sads init` (database, API token, shared knowledge) and `sads health`.
5. With `-Service` (Windows) or `--service` (Linux), it runs `sads service install`, so SADS starts at each logon.

**Upgrading.** Pull the new version, then run the script again. It upgrades in place and keeps your data and your token.

If the script says the uv tool directory is not on your `PATH`, run `uv tool update-shell` and open a new terminal.

### Where the data goes

`SADS_HOME` defaults to `%LOCALAPPDATA%\SADS` on Windows and `~/.local/share/sads` on Linux. Set the `SADS_HOME` environment variable to use another location.

| Path | Content |
|---|---|
| `sads.db` | Projects, missions, tasks, runs, gate results, approvals, audit chain, knowledge |
| `config/providers.yaml` | Your LLM providers (references to keys, never keys) |
| `config/api_token` | The API bearer token (owner-only file) |
| `logs/` | Application and gate logs |
| `runs/` | Per-run policy and hook audit files |
| `transcripts/` | Agent conversations |
| `worktrees/` | One git worktree per active task (transient) |
| `backups/` | Default location for `sads backup create` |

## Option B: Docker

The image contains the API, the dashboard and the scheduler. It runs as an unprivileged user (uid 10001) and keeps all data in the `/data` volume.

```sh
docker compose -f docker/compose.yaml up -d --build
docker compose -f docker/compose.yaml exec api sads token show
```

The dashboard is then at <http://127.0.0.1:8765>. The compose file publishes the port on `127.0.0.1` only.

- **Repositories.** They must be mounted into the container. The compose file mounts `./repos` (next to `compose.yaml`) at `/repos`. Register a repository with `docker compose -f docker/compose.yaml exec api sads project add /repos/<name>`. A repository whose files belong to another user (always the case for Windows mounts) also needs `git config --global --add safe.directory /repos/<name>` inside the container.
- **Providers.** In the image, agents reach models over HTTP (`openai_compat`, `anthropic`, `gemini`). The Claude Code CLI and other agent CLIs are not installed in the image; use the script installation for them.
- **API keys.** Pass them as environment variables of the `scheduler` and `api` services, and reference them as `env://VAR` in `providers.yaml`. Never write a key in the compose file.

To build the image only: `docker build -f docker/Dockerfile -t sads .` (from the repository root).

## After installing

### 1. Check the installation

```sh
sads health      # SADS_HOME, database reachable, schema up to date
```

### 2. Start the services

```sh
sads up          # API + dashboard on http://127.0.0.1:8765, and the scheduler
```

`sads up` starts what is not already running, waits for the API, then opens the dashboard **already signed in**, through a one-time link valid 60 seconds. Ctrl+C stops what it started. Its options: `--no-browser`, `--port`, `--max-concurrency`, `--no-scheduler`, `--log-file`.

The two processes can also be run separately, for example in two terminals: `sads serve` (API and dashboard) and `sads run` (scheduler: agents, gates, review, integration). Then sign in to the dashboard with `sads open`, or by pasting the token from `sads token show`.

To start SADS automatically when you log on, run `sads service install`, or pass `-Service` / `--service` to the install script (see [Operations](operations.md#processes)).

### 3. Declare your providers

SADS works with any LLM. Either:

- run `sads provider init-claude` if the Claude Code CLI is installed and logged in;
- add one on the dashboard's **Providers** page (**Add a provider**); or
- copy `configs/providers.example.yaml` to `<SADS_HOME>/config/providers.yaml` and keep the providers you use: OpenAI-compatible endpoints (OpenAI, Ollama, vLLM, LM Studio, OpenRouter, Mistral…), the Anthropic API, Gemini, or another agent CLI.

API keys are references:
- `env://OPENAI_API_KEY` reads an environment variable;
- `secret://openai` reads the OS keychain (`sads secret set openai`).

A key typed in the dashboard goes straight to the keychain.

Every field, and how SADS chooses a model, is explained in [Configuring providers](providers.md). Then verify each model:

```sh
sads provider test <provider-id> --model <model>
```

### 4. Register a project

```sh
sads project scan C:\path\to\repo     # read-only: detects stacks and proposes gates
sads project add C:\path\to\repo --accept-proposal
```

Review the proposed `.sads/project.yaml`, especially the gates: they are the commands that decide whether work is accepted. You can write the file yourself and commit it to the repository instead. The [user guide](user-guide.md) covers missions.

## Uninstalling

```sh
uv tool uninstall sads
```

Then delete `SADS_HOME` if you no longer need the data; take a backup first (`sads backup create`). SADS never modifies your repositories outside the branches it creates (`sads/...`) and the deliveries you approve.
