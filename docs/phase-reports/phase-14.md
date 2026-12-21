# Phase 14 — Charts, Prometheus and Grafana

Date: 2026-12-21 · Result: **passed**

This phase adds two ways to look at SADS's figures over time:

- a **Charts** page in the dashboard, in the manner of Grafana;
- a **Prometheus** endpoint, with a ready Prometheus and Grafana setup and alert rules.

## Delivered

| Part | Content |
|---|---|
| Prometheus text (`sads/monitoring/prometheus.py`, `GET /api/v1/metrics/prometheus`) | Behind the API token. Computed from the database at each scrape. Counters: runs, tokens, cost, gate results, selected events. Summaries: run and gate durations. Gauges: tasks and missions by state, pending approvals, scheduler (alive, processes, paused, concurrency), providers (on, paused with reason, budget, spent today), failing webhooks, version. Labels carry names only |
| Observability setup (`docker/observability/`) | Compose file with Prometheus v3.5.0 (token from `credentials_file`, 90 days kept) and Grafana 12.1.1 (data source and **SADS** dashboard provisioned, anonymous read-only viewing). Both on 127.0.0.1 only. A dashboard of 20 panels with **Project** and **Provider** filters. Six alert rules |
| Time series (`sads/monitoring/series.py`, `GET /api/v1/metrics/series`) | Buckets aligned on the step, 1 min to 1 day, at most 500. Runs by outcome, role, provider, model or project (at most 8 series, the rest as "other"). Agents at work as the peak of simultaneous runs (a sweep over start and end times). Duration average and p95. Cost, tokens, gates, tasks finished. Project filter. Totals |
| Charts page (`dashboard/src/pages/Charts.tsx`, `dashboard/src/timeseries.tsx`) | Presets 1 h to 30 days and exact dates; auto-refresh 10/30/60 s; group by; project. Totals with animated counters and sparklines. Seven panels sharing one crosshair: drag to zoom (back stack), double-click to zoom out, the legend isolates a series and gives its total, a table view. A tooltip drawn in SVG (the CSP forbids inline styles). Each series keeps its colour for the session, from the validated 8-colour palette in light and dark; outcomes use the status colours, named. Animations stop under `prefers-reduced-motion`. EN and FR |
| Documentation | `docs/observability.md` (and `docs/fr/observabilite.md`): the page, the metric list, starting Prometheus and Grafana on Windows, Docker and Linux, the dashboard, the alerts. Also `api.md`, ARCHITECTURE, the user guides and the READMEs |
| Dependency | `prometheus-client` as a **dev** dependency only: the tests read the exported text with its official parser |

## Verification (actual output)

Python suite:

```
712 passed, 6 deselected, 1 warning in 601.29s (0:10:01)
```

The warning is the `httpx` deprecation notice from `starlette.testclient`, as in phase 10.

Static checks:

```
All checks passed!
248 files already formatted
Success: no issues found in 116 source files
```

Dashboard build and browser tests, run twice:

```
✓ built in 658ms
  28 passed (1.2m)
  28 passed (1.1m)
```

**Prometheus and Grafana, run for real against this machine's SADS** (Docker Desktop, the API on 127.0.0.1:8766; a temporary copy of `prometheus.yml` pointed at that port):

- Docker Desktop reaches the host's 127.0.0.1 through `host.docker.internal`: a container got HTTP 200 from `/livez`.
- **Before the API was restarted with the new route:** the target was `down` with HTTP 404, and the alert `SadsUnreachable` went to `pending`.
- **After the restart:**
  - the target was `up`;
  - `sum(sads_runs_total)` returned 32 and `sum(sads_provider_spent_today_usd)` returned 1.61428218, the same figures as the database;
  - all six alert rules loaded with health `ok`.
- Grafana 12.1.1 reported `database: ok`, and the **SADS** dashboard was provisioned in its folder. All panel queries ran against Prometheus without error and returned series over the last 20 minutes.
- A screenshot showed the panels with data.
- After the screenshot, "Agents at work" showed "No data" when nobody worked. It now has a total that is 0.
- The test setup was removed afterwards with `down -v`, together with its temporary configuration.

One change came after this run: run and gate durations became the `summary` type. The series names that the panels query (`_sum`, `_count`) are unchanged.

## Behaviour verified by tests

- `tests/integration/test_charts_metrics.py` (9 tests):
  - the text parses with the official parser;
  - counts, costs, tokens, durations, gates, every task state, scheduler pause, provider pause with reason, budget and spending, failing webhook, events;
  - no goal, title or error text appears;
  - every metric used by the Grafana dashboard and the alert rules exists;
  - Prometheus reads the token from a file, and every port is on 127.0.0.1;
  - the route needs the token and sends the right content type;
  - bucket alignment and limits;
  - outcome and role grouping, peak concurrency, average and p95, cost by group;
  - folding into "other" with totals preserved;
  - gates and tasks with and without the project filter;
  - errors: unknown project or group, a range that ends before it starts.
- Playwright, "charts show the period…":
  - totals;
  - legend entries, and isolating one series and back;
  - the tooltip on hover;
  - dragging zooms in and **Back** returns;
  - the table view;
  - grouping by role.
- Real data, by screenshots: 7 days in English and light mode, then zoomed in French and dark mode.

## Failures during the phase

- **Durations exported as two counters.** `_sum` and `_count` were first two counter families. The official parser then did not see `_sum` as a sample of that name, and the test failed. They are now one `summary` per duration, which is the Prometheus convention.
- **A wrong expectation in a test.** The test expected 3 agents at the same time; the runs it created never all overlap, so 2 is right. The test was wrong, not the code.
- **Metric-name check.** It first compared family names, then sample names. Families without samples (no gate, no webhook in the test) were then missing. It now reads the `# TYPE` lines.
- **First draft of "agents at work".** It counted every run that touched a bucket, which gave 16 for an hour where at most 2 ran at once. It now computes the true peak of simultaneous runs.
- **Seen on screenshots, then fixed:**
  - the tooltip swatch was white (a CSS selector matched the wrong rectangle);
  - a sparkline overflowed its card;
  - ticks such as 11.3 or 3.8 appeared on counts (counts now use whole steps; durations use 30 s, 1 min, 2 min…);
  - 7-day axes showed hours without the date;
  - a single point between gaps was invisible on line charts (it now has a marker).

## Not done

- **No automated test starts Prometheus and Grafana.** That was checked by hand, as described above. The automated tests check the files and that every metric they name exists.
- **Linux was not tested.** Docker on Linux cannot reach the host's 127.0.0.1; the documentation gives `network_mode: host` or a native Prometheus.
- **No Alertmanager.** Alerts show in Prometheus; sending them on needs an Alertmanager or Grafana alerting.
- **The Charts page keeps its settings for the browser tab only.** There is no shareable link.
- **The Prometheus and Grafana images pulled for the check are still on this machine** (`prom/prometheus:v3.5.0`, `grafana/grafana:12.1.1`). The compose file uses them.
