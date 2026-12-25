# Operating SADS

This guide is for running SADS day to day. It covers:
- running it as services;
- watching it;
- backing it up and restoring it;
- upgrading;
- fixing common problems.

## Processes

SADS has two long-running processes. They share the database and can be restarted independently. `sads up` starts both (only those not already running) and supervises them; `sads down` stops a `sads up` running in the background:

| Command | Role |
|---|---|
| `sads up` | Starts the two below, opens the dashboard signed in. `--log-file` sends all output to a file, for running without a console |
| `sads serve` | HTTP API and dashboard (default `127.0.0.1:8765`) |
| `sads run` | Scheduler: dispatches agents, runs gates, reviews, integrates. `--max-concurrency N` (default 2) caps simultaneous tasks; `--retry-base-seconds` sets the first retry delay (default 30 s, doubling per attempt) |

Planning (`sads mission plan-auto`) and delivery run in the process that calls them.

Stopping or killing the scheduler is safe. On its next start, the scheduler:
- closes interrupted runs;
- stops orphaned agent processes it started (and only those);
- puts the tasks back in the queue;
- resumes agent sessions where possible.

The end-to-end test kills it mid-task to prove this.

### Starting at logon: `sads service`

```sh
sads service install     # start 'sads up' at each logon
sads service status      # installed? running?
sads down                # stop the running services (they start again at the next logon)
sads service uninstall   # remove the automatic start
```

Nothing needs administrator rights:
- **Windows:** a scheduled task `SADS` for the current user, at logon, with normal rights (`/RL LIMITED`). It runs `sads up --no-browser` with `pythonw`, so no console window appears. Output goes to `SADS_HOME/logs/up.log`. Open the dashboard with `sads open`.
- **Linux:** a systemd user unit, `~/.config/systemd/user/sads.service`, enabled with `systemctl --user`. Start it at once with `systemctl --user start sads`. To keep it running after you log out, run `loginctl enable-linger` once.

Provider keys must be reachable by that process: `sads secret set` (the keychain of the same user), or variables of the user's environment.

### As separate services on Linux (systemd, user units)

To supervise the API and the scheduler separately, write two units instead. `~/.config/systemd/user/sads-api.service`:

```ini
[Unit]
Description=SADS API and dashboard

[Service]
ExecStart=%h/.local/bin/sads serve
Restart=on-failure

[Install]
WantedBy=default.target
```

Write `sads-scheduler.service` the same way, with `ExecStart=%h/.local/bin/sads run`. Put provider keys in `Environment=` lines or an `EnvironmentFile=` readable only by you. Then run:

```sh
systemctl --user daemon-reload
systemctl --user enable --now sads-api sads-scheduler
```

### As separate services on Windows

`sads service install` covers the usual case. To supervise the two processes separately, create two Task Scheduler tasks, "At log on", running `sads.exe serve` and `sads.exe run` from the uv tool directory (`uv tool dir --bin`). Set them to restart on failure.

Provider keys stored with `sads secret set` are read from the Windows Credential Manager of the same user.

### With Docker

`docker compose -f docker/compose.yaml up -d` runs `init` once, then `api` and `scheduler` (see [Installation](installation.md#option-b-docker)). Both containers use the `/data` volume.

## Watching

| Check | How |
|---|---|
| Is everything up? | `GET /api/v1/health` (token required): database, schema, disk, and `services` for the scheduler heartbeat and each provider. The Docker image declares a healthcheck on it. `GET /livez` needs no token and only says the process is up |
| Is the installation sound? | `sads health` checks the database and the schema without the server |
| Is work flowing? | `sads metrics` or the Monitoring page: queue depth, success rates, gate pass rates, scheduler status. A scheduler not seen for 60 s is reported as down |
| Over a period? | The Charts page, or Prometheus and Grafana: [Charts, Prometheus and Grafana](observability.md) |
| Has anything been tampered with? | `sads audit verify`: exit code 0 if intact, 2 if broken |
| What did it cost? | The Costs page, or `GET /api/v1/costs?days=30` |

Logs live in `SADS_HOME/logs/`, one JSON-lines file per channel (`application`, `agents`, `providers`, `security`). Each file rotates at 10 MB and keeps 5 old files. Gate logs are in `logs/gates/<task>/` and are never rotated: they are evidence, referenced by SHA-256 from the database.

## Backup and restore

```sh
sads backup create                       # SADS_HOME/backups/sads-backup-<UTC time>.zip
sads backup create --output D:\backups\sads.zip
sads backup verify  <file.zip>           # manifest and every file hash
sads backup restore <file.zip>           # into an empty SADS_HOME
sads backup restore <file.zip> --force   # existing data is moved aside first
```

**What a backup holds.**
- A consistent copy of the database, taken with SQLite's online backup API. Taking a backup while `sads serve` and `sads run` are working is safe.
- `config/providers.yaml`, the logs, the per-run policy and hook audit files, and the transcripts.
- A manifest with the schema revision and the SHA-256 of every file.

**What it does not hold.**
- The API token: a restored installation creates a new one, so sign in again.
- Worktrees: they are transient, and tasks recreate them.
- Locks and older backups.
- Keys stored in the OS keychain or the environment (provider keys, webhook addresses): re-create them on a new machine.

**What restore checks.** Restore refuses, without touching anything, in each of these cases:
- the archive does not match its manifest;
- a file's hash differs;
- a member would land outside `SADS_HOME`;
- the backup comes from a newer SADS schema;
- a scheduler is running;
- the database is still open by another process (stop `sads serve` and `sads run` first).

**What restore does.**
1. Without `--force`, it also refuses when `SADS_HOME` already has data. With `--force`, the current data is moved to `backups/pre-restore-<time>/`: it is never deleted.
2. It extracts the archive and checks the database's integrity.
3. It points stored paths at the new `SADS_HOME`, so a backup can move between machines and directories.
4. It migrates the schema to the current version.
5. It verifies the audit chain.

**Moving to another machine.** Projects keep their repository path. Clone the repositories at the same paths, or register them again.

**Keep backups as sensitive as your source code.** They contain transcripts and code excerpts. Schedule `sads backup create` daily, for example with cron, systemd timers or Task Scheduler, and copy the files off the machine.

## Upgrading

1. Take a backup: `sads backup create`.
2. Stop `sads run`, then `sads serve` (or `sads down` if `sads up` started them).
3. Update the code: `git pull` in the checkout, then run `scripts/install.ps1` or `scripts/install.sh` again. With Docker: `docker compose ... build`, then `up -d`.
4. The install script runs `sads init`, which applies database migrations. Otherwise run `sads db upgrade`.
5. Start `sads serve` and `sads run` again (or `sads up`), and check `sads health`.

Migrations only move forward. To go back, restore the backup taken in step 1 with the older version.

## Troubleshooting

Start with `sads doctor`: it reads the installation, the providers, the budgets, the services and the waiting work, and prints what blocks progress with the command that fixes it. It changes nothing, and exits with code 1 when it finds a problem.

| Symptom | Cause and fix |
|---|---|
| Tasks stay `ready` | No scheduler is running (Monitoring page, `/health` services): start `sads run`, or **Start the scheduler** on the Overview. Or the scheduler is paused. Or no provider can serve the role: check the task's last error and `sads provider list` |
| A task is `needs_human` | It used all its attempts, or it hit something only a human can decide. Read `sads task show <id>` (last error, gate logs, review findings), fix the cause (for example a gate command), then `sads task requeue <id>` |
| `retry_wait` keeps coming back | The same failure repeats. Read the evidence in the task. A provider that is rate-limited, out of credit or down pauses itself instead of consuming attempts |
| A provider shows as failing | Run `sads provider test <id> --model <m>`. Check the key reference (`env://`, `secret://`) and the endpoint |
| Delivery refused: `main` has moved | Someone committed to `main` during the mission. Merge `main` into the mission's integration branch, run `sads mission verify`, then approve the new commit |
| Delivery refused: uncommitted changes | Your checkout of `main` is dirty. Commit or stash, then deliver again |
| A worktree cannot be removed (Windows) | A process (editor, antivirus) still holds a file. SADS retries; otherwise close the program, then remove it with `git worktree remove --force <path>` and `git worktree prune` in the project |
| A gate is `skipped` | Its tool is not installed where the gate runs (host or image). Skipped never counts as passed: install the tool or fix the command |
| A gate fails on a dependency download in Docker | Docker gates have no network unless `network: true` is set on the gate in `project.yaml` |
| `database is locked` | Another program keeps a write transaction open on `sads.db` (a database browser, for example). Close it. Several `sads run` processes on one `SADS_HOME` are supported (leases keep them from taking the same task), but each one adds write contention |
| Dashboard shows "invalid token" | The token changed (for example after a restore). Run `sads open`, or `sads token show` and sign in again |
| "This sign-in link is invalid, expired or already used" | A link from `sads up` / `sads open` works once, for 60 seconds. Run `sads open` for a new one |
| `sads up` says the API did not answer | Another program uses the port (`--port`, or `SADS_API_PORT`), or the server failed: its error is printed above, or in `up.log` with `--log-file` |
| A webhook sends nothing | `sads notify list`: an error, or notices waiting? Is a scheduler running? **Send a test** on the Settings page gives the exact reason |
