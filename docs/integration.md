# Integrating SADS with your projects and tools

SADS works on Git repositories you already have, with the commands they already use. This page shows how to bring an existing project in, how to run the same checks as SADS in your CI, and how scripts can drive SADS.

## 1. Bring an existing repository in

```powershell
sads project scan C:\work\my-app        # read-only: proposes .sads/project.yaml
sads project add C:\work\my-app --accept-proposal --write-config
```

`scan` recognises Python, Node, CMake, .NET, Gradle and Android, Maven, Rust and Go projects, and proposes gates from the commands they already declare (`pytest`, `npm test`, `ctest`, `dotnet test`…). Review the proposal before accepting it. `--write-config` writes it into the repository, where you commit it like any other file. The [Configuration reference](configuration.md#what-a-gate-can-be) explains what a gate can be.

## 2. Run SADS's checks yourself

Before asking agents to work on a project, check that its gates pass:

```powershell
cd C:\work\my-app
sads project check
```

It runs the built-in secret scan on the committed changes, then every mandatory gate of `.sads/project.yaml`, in the order they are declared, exactly as SADS runs them for a task. The exit code is 0 when everything passes, 1 when a gate fails (the end of its log is printed), and 2 when the configuration is wrong. `--gate NAME` runs only some gates. It needs no SADS database, so it also works on a machine where SADS only has been installed.

## 3. The same contract in CI

Run `sads project check` in your pipeline, so changes made by people meet the same contract as changes made by agents.

GitHub Actions, in `.github/workflows/sads-check.yml`:

```yaml
name: SADS gates
on: [push, pull_request]
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0          # the secret scan compares with where the branch started
      - uses: astral-sh/setup-uv@v5
      - run: uv tool install git+https://github.com/sarakata64/SADS.git
      # Install here what your gates need (a compiler, Node, ...).
      - run: sads project check .
```

GitLab CI, in `.gitlab-ci.yml`:

```yaml
sads-check:
  image: python:3.12
  variables:
    GIT_DEPTH: "0"
  script:
    - pip install uv
    - uv tool install git+https://github.com/sarakata64/SADS.git
    - export PATH="$HOME/.local/bin:$PATH"
    - sads project check .
```

Gates that use secrets read them from environment variables (`env` in the gate). Give them through your CI's secret settings, never in the YAML.

## 4. Drive SADS from scripts

Everything the dashboard does goes through the local HTTP API, described in [API](api.md) and in `docs/api/openapi.json`. Every call takes the token shown by `sads token show`:

```powershell
$token = sads token show
$h = @{ Authorization = "Bearer $token" }
$m = Invoke-RestMethod -Method Post -Headers $h -ContentType "application/json" `
  -Uri http://127.0.0.1:8765/api/v1/projects/my-app/missions `
  -Body (@{ goal = "Add CSV export to the reports page" } | ConvertTo-Json)
Invoke-RestMethod -Method Post -Headers $h -Uri "http://127.0.0.1:8765/api/v1/missions/$($m.id)/plan-auto"
```

The API listens on 127.0.0.1 only. The token gives full control of SADS: keep it out of scripts you share and out of logs.

The `/api/v1/ws` WebSocket streams every event as it happens (task state changes, runs, approvals, provider pauses), for a script that reacts to them.

## 5. Where things live

| Kind | Where |
|---|---|
| A project's contract (gates, write scopes, instructions) | `.sads/project.yaml` in the project, versioned with it |
| What agents learned about a project | `.sads/knowledge/*.md` in the project |
| Providers, keys, budgets | `SADS_HOME/config/providers.yaml`, keys as `secret://` or `env://` references |
| Runs, logs, database | `SADS_HOME`, never in your repositories |

SADS never pushes and never merges into your main branch on its own: delivery always waits for your approval.
