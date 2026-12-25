# Phase 15 — Provider settings, webhook retries, alerts through Alertmanager, French reference

Date: 2026-12-25 · Result: **passed**

This phase closes gaps left by phases 13 and 14 and makes SADS easier to run without editing files:

- providers, their keys, models and routing can be edited from the dashboard;
- a webhook can change address, and notices that failed are sent again later;
- Prometheus alerts reach the team through an Alertmanager and SADS's webhooks;
- a view of the Charts page can be shared by link;
- the observability stack and the python-package template gates are checked by tests;
- the reference documentation exists in French.

## Delivered

| Part | Content |
|---|---|
| Provider settings (`sads/providers/config.py`, `sads/api/routes/agents.py`, `dashboard/src/providerSettings.tsx`, `pages/Providers.tsx`) | `edit_providers` validates the whole file before writing, keeps `providers.yaml.bak` and replaces the file atomically. Change any editable field, add or remove a provider (with its routing preferences), add, replace or remove a model (never the last one), change the routing. A key typed in the dashboard or with `sads provider set --key` goes to the OS keychain as `secret://provider-<id>` after a dry run; a key SADS kept is forgotten when replaced or when the provider is removed. Routes: `GET /providers/settings`, `PATCH /providers/{id}`, `POST /providers`, `DELETE /providers/{id}`, `POST`/`DELETE /providers/{id}/models…`, `PUT /providers/routing`. Changes apply from the next task, without restart |
| Webhook address (`notify/config.py`, `routes/notify.py`, `cli_notify.py`, `dashboard/src/webhooks.tsx`) | `PATCH /notifications/webhooks/{name}` takes `url` (stored in the keychain) or `url_ref`; the old stored address is forgotten. `sads notify address NAME` asks for it hidden. A **Change address** form in the dashboard |
| Retry queue (`notification_retries`, migration 0008, `sads/notify/relay.py`) | A failed delivery is kept and sent again after 1 min, 5 min, 15 min, 1 h, 3 h and 6 h; given up after a day, or when the webhook is removed. Retries are leased so two schedulers do not send twice. `notify.failed` records the attempt and the next try. `waiting` in the API, the CLI and the dashboard; `sads_webhook_waiting` in Prometheus |
| Alerts to the team (`POST /api/v1/alerts/prometheus`, `docker/observability/alertmanager.yml`) | Alertmanager v0.28.1 added to the compose file, on 127.0.0.1:9093, with the token from `credentials_file`. Each alert (at most 50 per call) becomes a `monitoring.alert` event, keeping names only, and reaches the webhooks of the `problems` group as "Alert: …" / "Resolved: …" (EN and FR). `SADS_ALERTMANAGER_CONFIG` and `SADS_ALERT_RULES` select local copies |
| Shareable Charts view (`pages/Charts.tsx`, `App.tsx`) | The address carries range or from/to, group, project and refresh (`#/charts?range=7d&group=role`); it wins over the tab's saved settings. **Copy link** |
| Tests of packaging | `test_python_template_gates_pass_on_the_rendered_project` renders the python-package template and runs its gates with uv. `tests/packaging/test_observability.py` starts Prometheus, Alertmanager and Grafana next to a temporary SADS |
| Repository | `*.tsbuildinfo` ignored and `dashboard/tsconfig.tsbuildinfo` removed from git |
| Documentation | French reference: `docs/fr/installation.md`, `configuration.md`, `fournisseurs.md`, `agents.md`, `exploitation.md`, `securite.md`, `api.md`, `preparation-production.md`, and a full `observabilite.md`. English pages updated: configuration, providers, observability, api, operations, security, installation, user guide, readiness, ARCHITECTURE, READMEs. A broken anchor in the French site tutorial fixed |

## Verification (actual output)

Python suite:

```
718 passed, 8 deselected, 1 warning in 609.53s (0:10:09)
```

The warning is the `httpx` deprecation notice from `starlette.testclient`, as in earlier phases. An earlier run of this phase had one failure, `test_api_agents::test_list_and_probe_providers` (see below).

Static checks:

```
All checks passed!
258 files already formatted
Success: no issues found in 117 source files
```

Dashboard build and browser tests, run twice:

```
✓ built in 879ms
  29 passed (1.2m)
  29 passed (1.1m)
```

Packaging tests (marker `packaging`, not in the default suite), run on this machine with Docker Desktop 29.10.1:

- python-package template gates: **passed** (12.9 s).
- Observability stack: **passed** (233 s). Prometheus target `up` with the token, `sads_info` = 1, the 7 rules (6 shipped plus the test's `SadsStackTest`) healthy, the test alert received by a webhook with the title "Alert: SadsStackTest" after passing through the Alertmanager and SADS, Grafana healthy with the **SADS** dashboard and a working data source. No container or volume was left afterwards.

## Behaviour verified by tests

- `tests/integration/test_notify.py`: a failed notice waits, is sent again after the backoff, then is given up; retries older than a day or of a removed webhook are dropped; the address of a webhook changes through the API and with `sads notify address` (typed, not echoed); the address SADS kept is replaced in the keychain and forgotten when the webhook moves to an `env://` reference; plain HTTP and `url` with `url_ref` are refused; Prometheus alerts reach the webhooks through SADS, firing and resolved.
- `tests/integration/test_control.py`: the dashboard routes edit a provider, its key (into a keychain double, never the real one), models and routing, and add and remove a provider; the CLI changes a provider's address and key.
- `tests/integration/test_charts_metrics.py`: the Prometheus file has an `alerting` section, `alertmanager.yml` reads the token from a file and posts to the SADS route, and the compose file has the three services on 127.0.0.1.
- Playwright: the Charts address round trip; changing a webhook address and refusing a plain-HTTP one; a new scenario that edits a provider, gives it a key and a model, changes the routing, and adds and removes a provider.

## Changes of behaviour to note

- **`GET /providers` now shows `api_key_ref`** (for example `env://OPENAI_API_KEY` or `secret://provider-x`) so the settings form can show where the key comes from. It never shows the key itself; `test_api_agents.py` was changed from "references are not exposed" to checking exactly that, with the variable set.
- The Problems group of webhooks now includes `alert.firing` and `alert.resolved`.

## Failures during the phase

- **`test_list_and_probe_providers` failed** in the first full run: it asserted that key references never appear, which the new settings view contradicts on purpose. The assertion was replaced as described above.
- **The hover check of the Charts test was flaky** right after a build: the tooltip sometimes did not appear on the first mouse move. It is now retried (`toPass`) with two moves; it then passed 4 out of 4 with `--repeat-each=4`, and in both full runs.
- **The retry test moved the clock 25 hours** and new events were then ignored; the clock is set back before the second part.
- **The routing form was recreated after saving** (a React `key`) and lost its "Saved" message; the key was removed.
- **An empty provider list showed "empty"** and hid the form to add one; the list is now rendered by hand.
- Strict-mode locator conflicts in Playwright (several **Save** buttons, a "coder" cell) were fixed by narrower locators.

## Not done

- **No real Slack, Teams or Discord channel** was used: deliveries were checked against local webhook receivers.
- **Linux was not tested for the observability stack**; the documentation gives `network_mode: host`.
- **No real Windows scheduled task** was created for backups.
- **No release was published**, and macOS is still untested.
- The Alertmanager image `prom/alertmanager:v0.28.1` pulled for the test is still on this machine, as are the Prometheus and Grafana images.
