# Charts, Prometheus, Alertmanager and Grafana

SADS gives you its figures two ways:

- **The Charts page of the dashboard**, with nothing to install: activity over a period you choose, in the manner of Grafana.
- **A Prometheus endpoint**, for Prometheus and Grafana: long history, your own dashboards, alerts that reach your team chat, and SADS next to your other services.

Both read the same recorded facts (runs, gate results, tasks, events). Neither stores anything twice in SADS.

## 1. The Charts page

Open **Charts** in the dashboard's menu.

| What | How |
|---|---|
| Period | **1 h**, **6 h**, **24 h**, **7 days**, **30 days**, or exact dates in **From** / **to** |
| Zoom in | Drag across any chart. **Back** returns to the previous period; double-click or **Zoom out** doubles it |
| Values at a moment | Hover a chart: every panel shows the same moment (shared crosshair), the panel under the pointer lists the values |
| One series alone | Click its legend entry; click again to see them all. The legend also gives the total (or the average or maximum) over the period |
| The numbers | **Table** on a panel shows the same values as a table |
| Grouping | **Group by** outcome, role, provider, model or project (runs and cost) |
| One project | **Project** |
| Refresh | Every 10, 30 or 60 s. A preset period moves with the clock; a zoomed one stays where it is |
| Share a view | The address keeps the period, grouping, project and refresh (`#/charts?range=7d&group=role`). **Copy link** puts it on the clipboard: whoever opens it, with the token, sees the same view |

Panels: runs started, agents at work (the most runs in progress at the same moment in each interval), run duration (average and 95th percentile of the runs that ended), cost, tokens, gate results, and tasks finished (done, failed, waiting for a person). Above them are the totals of the period.

Each point is one interval: 1 minute for an hour, 15 minutes for a day, 3 hours for a week, 12 hours for a month. A chart shows at most 8 series; the smallest are added up as "other". The same data comes from `GET /api/v1/metrics/series` ([API](api.md)).

## 2. Prometheus and Grafana

### What SADS exposes

`GET /api/v1/metrics/prometheus` returns the Prometheus text format. Like every route, it needs the API token. Prometheus sends it from a file (`authorization: credentials_file`), so the token is never written in a configuration file.

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `sads_runs_total` | counter | project, role, provider, model, outcome | Agent runs started |
| `sads_runs_active` | gauge | project, role, provider | Runs in progress now |
| `sads_run_duration_seconds` | summary (`_sum`, `_count`) | project, role, provider, model | Duration of finished runs |
| `sads_tokens_total` | counter | project, role, provider, model, direction | Tokens in and out |
| `sads_cost_usd_total` | counter | project, role, provider, model | Estimated cost |
| `sads_gate_results_total` | counter | project, gate, status | Gate results |
| `sads_gate_duration_seconds` | summary | project, gate, status | Time spent in gates |
| `sads_tasks` | gauge | project, state | Tasks now, every state (0 included) |
| `sads_missions` | gauge | project, status | Missions now |
| `sads_approvals_pending` | gauge | | Approvals waiting for a person |
| `sads_scheduler_up`, `sads_scheduler_processes` | gauge | | A scheduler is alive; how many |
| `sads_scheduler_paused`, `sads_scheduler_concurrency` | gauge | | Paused by a person; tasks allowed at once |
| `sads_provider_enabled`, `sads_provider_paused` | gauge | provider (and reason) | Switched on; paused (credit, usage limit…) |
| `sads_provider_daily_budget_usd`, `sads_provider_spent_today_usd` | gauge | provider | Budget and spending today (UTC) |
| `sads_events_total` | counter | topic | Missions created, finished, delivered; approvals; pauses; budgets reached; webhook failures |
| `sads_webhook_failing` | gauge | webhook | The last delivery failed |
| `sads_webhook_waiting` | gauge | webhook | Notices waiting to be sent again |
| `sads_info` | gauge | version | Always 1 |

Labels hold names only: project, role, provider, model, gate, state. No goal, title, path, error text or secret ever appears.

### Start Prometheus, Alertmanager and Grafana (Docker)

`docker/observability/` holds a ready setup:

- Prometheus scrapes SADS every 30 s and keeps 90 days.
- Grafana has the Prometheus data source and the **SADS** dashboard already loaded.
- The alert rules are in `alerts.yml`; the Alertmanager passes firing alerts on to SADS (`alertmanager.yml`).

All three are published on 127.0.0.1 only (ports 9090, 9093 and 3000).

On Windows, with SADS started by `sads up`:

```powershell
$env:SADS_TOKEN_FILE = "$env:LOCALAPPDATA\SADS\config\api_token"
docker compose -f docker/observability/compose.yaml up -d
```

Open <http://127.0.0.1:3000>: the SADS dashboard is the home page. Prometheus is on <http://127.0.0.1:9090>.

| Situation | What to change |
|---|---|
| SADS on another port than 8765 | Copy `prometheus.yml` to `docker/observability/prometheus.local.yml` and `alertmanager.yml` to `alertmanager.local.yml`, change the port in both, and set `$env:SADS_PROMETHEUS_CONFIG = "prometheus.local.yml"` and `$env:SADS_ALERTMANAGER_CONFIG = "alertmanager.local.yml"` |
| Your own alert rules | Copy `alerts.yml` to `alerts.local.yml`, edit it, and set `$env:SADS_ALERT_RULES = "alerts.local.yml"` |
| `SADS_API_TOKEN` set instead of the token file | Write the token to a file only you can read, and point `SADS_TOKEN_FILE` to it |
| SADS in Docker (`docker/compose.yaml`) | It publishes 127.0.0.1:8765 too, so the same setup works. Write the token to a file, outside the repository: `docker compose -f docker/compose.yaml exec api sads token show | Out-File -Encoding ascii -NoNewline $HOME\sads_token` (PowerShell; `> ~/sads_token` in a POSIX shell), and set `SADS_TOKEN_FILE` to that file |
| Linux | Docker on Linux cannot reach the host's 127.0.0.1 through `host.docker.internal`. Run the Prometheus and Alertmanager services with `network_mode: host` and the address `127.0.0.1:8765` in both files (then Prometheus reaches the Alertmanager on `127.0.0.1:9093`), or install them as packages with the same files |

Stop it with `docker compose -f docker/observability/compose.yaml down`. Add `-v` to also delete the history.

**Grafana access.** Anyone who can open 127.0.0.1:3000 on this machine sees the dashboards, read-only. To edit, sign in as `admin` (password `admin`, which Grafana asks you to change at first sign-in).

### Without Docker

Install Prometheus and Grafana, then:

- use `docker/observability/prometheus.yml` with the target `127.0.0.1:8765`, `credentials_file` pointing to your token file and the Alertmanager on `127.0.0.1:9093`;
- use `docker/observability/alertmanager.yml` with the address `http://127.0.0.1:8765/api/v1/alerts/prometheus` and the same token file;
- in Grafana, add a Prometheus data source with the UID `sads-prometheus`;
- import `docker/observability/grafana/dashboards/sads.json` (**Dashboards → New → Import**).

### The Grafana dashboard

| Row | Panels |
|---|---|
| Now | Scheduler running or stopped, scheduling on or paused, agents at work, tasks waiting, waiting for a person, spent today |
| Activity | Runs started per hour by outcome, agents at work by role, tasks by state, average run duration by role |
| Quality | Gate pass rate, gate results per hour by gate |
| Cost and providers | Cost per hour by provider, tokens per hour, daily budget used, provider paused |

**Project** and **Provider** filters at the top apply to every panel. The dashboard is provisioned from the file and is read-only in Grafana. To change it, save a copy, or edit `sads.json`.

### Alerts

`alerts.yml` defines six rules. Prometheus shows them on <http://127.0.0.1:9090/alerts>, and the Alertmanager on <http://127.0.0.1:9093>.

| Alert | When |
|---|---|
| `SadsUnreachable` | Prometheus cannot read SADS for 2 minutes (API stopped, wrong port, wrong token) |
| `SadsSchedulerDown` | Tasks are ready but no scheduler has run for 5 minutes |
| `SadsProviderPaused` | A provider has been paused for 15 minutes |
| `SadsBudgetReached` | A provider's daily budget is reached |
| `SadsTasksNeedAPerson` | Tasks or approvals have waited for a person for 30 minutes |
| `SadsWebhookFailing` | A webhook has been failing for 10 minutes |

### Alerts to your team

The Alertmanager posts each alert to `POST /api/v1/alerts/prometheus` on SADS, with the API token read from the same file. SADS records it as a `monitoring.alert` event (name, state, severity, summary and provider only) and its webhooks pass it on:

```text
Prometheus  →  Alertmanager  →  SADS (/api/v1/alerts/prometheus)  →  Slack, Teams, Discord or JSON
```

- A webhook receives alerts when its events include the `problems` group (the default), or the kinds `alert.firing` and `alert.resolved`. Set the webhooks up first: [Configuration, section 10](configuration.md#10-team-notifications-notificationsyaml).
- The message reads "Alert: SadsProviderPaused" with the rule's summary, and "Resolved: …" when it ends. It links to the Charts page.
- Alerts that fire together are sent as one group after 30 s; an alert that lasts is repeated every 4 hours (`alertmanager.yml`).
- The scheduler sends the messages, as for every notice: with no scheduler, they wait. `SadsUnreachable` cannot reach SADS by definition: the Alertmanager page shows it.
- To send alerts somewhere SADS does not know, add a receiver to `alertmanager.yml` ([Alertmanager configuration](https://prometheus.io/docs/alerting/latest/configuration/)).

Without Prometheus, SADS's own webhooks already tell your team when a provider is paused, a budget is reached or a task fails ([Configuration, section 10](configuration.md#10-team-notifications-notificationsyaml)).

### Checking the setup automatically

`uv run pytest -m packaging tests/packaging/test_observability.py` starts the three services in Docker next to a temporary SADS, with their own ports and project name, and checks that Prometheus reads SADS with the token, that the rules load, that an alert reaches a webhook through the Alertmanager and SADS, and that Grafana serves the dashboard with a working data source. It removes its containers and volumes afterwards.
