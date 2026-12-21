# Charts, Prometheus and Grafana

SADS gives you its figures two ways:

- **The Charts page of the dashboard**, with nothing to install: activity over a period you choose, in the manner of Grafana.
- **A Prometheus endpoint**, for Prometheus and Grafana: long history, your own dashboards, alerts, and SADS next to your other services.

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
| `sads_info` | gauge | version | Always 1 |

Labels hold names only: project, role, provider, model, gate, state. No goal, title, path, error text or secret ever appears.

### Start Prometheus and Grafana (Docker)

`docker/observability/` holds a ready setup:

- Prometheus scrapes SADS every 30 s and keeps 90 days.
- Grafana has the Prometheus data source and the **SADS** dashboard already loaded.
- The alert rules are in `alerts.yml`.

Both are published on 127.0.0.1 only.

On Windows, with SADS started by `sads up`:

```powershell
$env:SADS_TOKEN_FILE = "$env:LOCALAPPDATA\SADS\config\api_token"
docker compose -f docker/observability/compose.yaml up -d
```

Open <http://127.0.0.1:3000>: the SADS dashboard is the home page. Prometheus is on <http://127.0.0.1:9090>.

| Situation | What to change |
|---|---|
| SADS on another port than 8765 | Copy `prometheus.yml` to `docker/observability/prometheus.local.yml`, change the target, and set `$env:SADS_PROMETHEUS_CONFIG = "prometheus.local.yml"` |
| `SADS_API_TOKEN` set instead of the token file | Write the token to a file only you can read, and point `SADS_TOKEN_FILE` to it |
| SADS in Docker (`docker/compose.yaml`) | It publishes 127.0.0.1:8765 too, so the same setup works. Write the token to a file, outside the repository: `docker compose -f docker/compose.yaml exec api sads token show | Out-File -Encoding ascii -NoNewline $HOME\sads_token` (PowerShell; `> ~/sads_token` in a POSIX shell), and set `SADS_TOKEN_FILE` to that file |
| Linux | Docker on Linux cannot reach the host's 127.0.0.1 through `host.docker.internal`. Run the Prometheus service with `network_mode: host` and the target `127.0.0.1:8765`, or install Prometheus as a package with the same `prometheus.yml` |

Stop it with `docker compose -f docker/observability/compose.yaml down`. Add `-v` to also delete the history.

**Grafana access.** Anyone who can open 127.0.0.1:3000 on this machine sees the dashboards, read-only. To edit, sign in as `admin` (password `admin`, which Grafana asks you to change at first sign-in).

### Without Docker

Install Prometheus and Grafana, then:

- use `docker/observability/prometheus.yml` with the target `127.0.0.1:8765` and `credentials_file` pointing to your token file;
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

`alerts.yml` defines six rules. Prometheus shows them on <http://127.0.0.1:9090/alerts>. To be notified, connect an Alertmanager or use Grafana alerting.

| Alert | When |
|---|---|
| `SadsUnreachable` | Prometheus cannot read SADS for 2 minutes (API stopped, wrong port, wrong token) |
| `SadsSchedulerDown` | Tasks are ready but no scheduler has run for 5 minutes |
| `SadsProviderPaused` | A provider has been paused for 15 minutes |
| `SadsBudgetReached` | A provider's daily budget is reached |
| `SadsTasksNeedAPerson` | Tasks or approvals have waited for a person for 30 minutes |
| `SadsWebhookFailing` | A webhook has been failing for 10 minutes |

For messages in a team chat without Prometheus, use SADS's own webhooks ([Configuration, section 10](configuration.md#10-team-notifications-notificationsyaml)).
