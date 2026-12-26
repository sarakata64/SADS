# SADS HTTP API

The dashboard uses this API, and it can be used to automate SADS. The full machine-readable description is [`docs/api/openapi.json`](api/openapi.json) (OpenAPI 3.1). A running server also serves it at `/openapi.json`, with interactive docs at `/docs`.

The committed `openapi.json` is generated from the code (`uv run python -m sads.api.export docs/api/openapi.json`). A test fails when it is out of date.

## Basics

| | |
|---|---|
| Base URL | `http://127.0.0.1:8765/api/v1` (`SADS_API_HOST`, `SADS_API_PORT`, or `sads serve --host/--port`) |
| Authentication | `Authorization: Bearer <token>` on every `/api/v1` endpoint, `/health` included. The token comes from `sads token show` (or `SADS_API_TOKEN`). Missing or wrong token: `401`. Open without the token: `GET /livez` (liveness, no data), `POST /api/v1/auth/exchange` (a one-time sign-in code is the credential) and `GET /preview/...` (a signed, expiring link is the credential) |
| Format | JSON in and out. Times are UTC ISO 8601. Ids are 32-character hex strings |
| Errors | `{"detail": "...", "error": "<kind>"}` with `400` (invalid request or refused operation), `404` (unknown id), `409` (a guard or state transition refused the operation), `422` (validation, with field details) |
| Actor | Decisions taken through the API (plan approval, approvals) are recorded as the human `user:<SADS_OWNER_NAME>`, default `user:owner` |

Binding to anything other than a loopback address needs `sads serve --allow-remote`. If you do that, put a TLS reverse proxy in front: the API itself speaks plain HTTP.

## Endpoints

**System**

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Database, schema, disk; `services` reports the scheduler and providers |
| GET | `/events?after=<seq>` | Event log by sequence number. `latest=true` returns the last `limit` events instead (still oldest first) |
| GET | `/metrics?days=7` | Run and gate statistics, queue, tasks by state |
| GET | `/metrics/series?from=&to=&step=&group=&project=` | Time series for the Charts page: runs (grouped by `outcome`, `role`, `provider`, `model` or `project`), agents at work, duration (average, 95th percentile), cost, tokens, gates, tasks finished, and totals. Default: the last 24 hours, about 100 buckets; at most 500 |
| GET | `/metrics/prometheus` | The Prometheus text format ([Charts, Prometheus and Grafana](observability.md)) |
| GET | `/costs?days=30` | Token use and cost estimates |

**Sign-in**

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/exchange` | `{"code"}`: a one-time code from `sads open` / `sads up` gives `{"token"}`, once, within 60 s. Otherwise `401` |

**Projects**

| Method | Path | Purpose |
|---|---|---|
| POST | `/projects/scan` | `{"path"}`: read-only scan and proposed configuration |
| POST | `/projects` | `{"path", "config"?, "write_config"?}`: register |
| GET | `/projects`, `/projects/{name-or-id}` | List, show |
| POST | `/projects/{ref}/reload` | Re-read `.sads/project.yaml` and re-index knowledge |
| PUT | `/projects/{ref}/budget` | Per-task budget kept by SADS in place of the file's: `{"per_task_usd": 5}`, `{"per_task_usd": null}` (no limit) or `{"follow_file": true}` |
| POST | `/projects/{ref}/archive` | Archive |
| GET | `/templates` | Project templates: name, description, files |
| POST | `/projects/init` | `{"path", "template", "name"?, "description"?}`: create the folder and repository from a template, commit, register (`201`). Never overwrites a file |

**Missions**

| Method | Path | Purpose |
|---|---|---|
| POST | `/projects/{ref}/missions` | `{"goal"}`: create (status `draft`) |
| GET | `/missions`, `/missions/{id}` | List; show with tasks |
| POST | `/missions/{id}/plan-auto` | Start planning by the Project Manager role (`202`; the result arrives as tasks and events) |
| POST | `/missions/{id}/plan` | `{"plan": {...}}`: attach your own plan |
| PUT | `/missions/{id}/plan` | `{"plan": {...}}`: replace a proposed plan while it awaits approval and no task has started. Recorded in the audit log |
| POST | `/missions/{id}/preview` | A signed link to the files of the integration (or delivered) commit, valid 15 minutes: `{"url", "commit", "entry", "expires_at"}`. `GET` on the URL needs no token; pages are served in a CSP sandbox, without scripts |
| POST | `/missions/{id}/approve` | `{"reason"?}`: approve the plan; tasks start |
| POST | `/missions/{id}/cancel` | Cancel |
| POST | `/missions/{id}/verify` | Re-run all gates on the integration commit |
| POST | `/missions/{id}/deliver` | Request delivery approval, or deliver once approved |

**Mission queue and roadmaps**

| Method | Path | Purpose |
|---|---|---|
| GET | `/projects/{ref}/queue` | Waiting goals in order, those already started (with their mission's status), `blocked_by` (the open mission the next one waits for) and `paused` |
| POST | `/projects/{ref}/queue` | `{"goals": [{"goal", "title"?}]}`: append, in order (201). The first starts when the project has no open mission and the scheduler runs |
| PATCH | `/queue/{id}` | `{"goal", "title", "index"}` (any): change a waiting goal or its place (`index` 0 starts next) |
| DELETE | `/queue/{id}` | Remove a waiting goal |
| POST | `/projects/{ref}/roadmaps` | `{"spec": "docs/SPEC.md", "instructions"?}`: the Project Manager reads the document (a path inside the repository, read-only) and proposes missions (202; `roadmap.proposed` or `roadmap.failed` follows) |
| GET | `/projects/{ref}/roadmaps`, `/roadmaps/{id}` | Roadmaps, newest first; one roadmap with its proposal |
| PUT | `/roadmaps/{id}` | `{"proposal": {"summary", "missions": [{"title", "goal", "phase"}]}}`: replace the proposed missions before approving |
| POST | `/roadmaps/{id}/approve`, `/roadmaps/{id}/reject` | Approve: the missions join the end of the queue (audited). Reject: `{"reason"?}` |

**Tasks and runs**

| Method | Path | Purpose |
|---|---|---|
| GET | `/tasks?project_id=&mission_id=&state=`, `/tasks/{id}` | List; show with dependencies |
| POST | `/tasks/{id}/cancel`, `/tasks/{id}/requeue` | `{"reason"?}` |
| GET | `/runs?task_id=&mission_id=&project_id=`, `/runs/{id}` | Agent runs |
| GET | `/runs/{id}/transcript` | The run's conversation (tail) |
| GET | `/gates?task_id=&mission_id=`, `/gates/{id}/log` | Gate results; log |

**Approvals and audit**

| Method | Path | Purpose |
|---|---|---|
| GET | `/approvals?status=pending` | Approval requests |
| GET | `/approvals/{id}/preview` | What the approval would allow (diff, command) |
| POST | `/approvals/{id}/approve`, `/approvals/{id}/reject` | `{"reason"?}` |
| GET | `/audit`, `/audit/verify` | Audit events; chain verification |

**Providers and knowledge**

| Method | Path | Purpose |
|---|---|---|
| GET | `/providers` | Declared providers: type, address, command, timeout, key reference (`api_key_ref`, never the key), budget; models with their capabilities, rank, limits, prices and verification status; and `paused` (reason, until, detail) when SADS is not using a provider right now |
| GET | `/providers/settings` | The routing (`strategy`, `preferences`, `role_overrides`, `require_verified`) and the values forms offer: provider types, capabilities, data locations, editable settings |
| PATCH | `/providers/{id}` | Any of `enabled`, `daily_budget_usd`, `description`, `base_url`, `command`, `timeout_s`, `data_location`; `null` goes back to the default. The key: `api_key` (the key itself, kept in the OS keychain as `secret://provider-<id>`) or `api_key_ref` (`env://` or `secret://`; `null` removes it). Changes `providers.yaml` in place (previous file: `providers.yaml.bak`); returns the provider |
| POST | `/providers` | Add a provider: `{"id", "type", "base_url", "command", "data_location", "description", "api_key" or "api_key_ref", "daily_budget_usd", "model": {...}}` (201). Everything is checked before a key reaches the keychain |
| DELETE | `/providers/{id}` | Remove a provider, its routing preferences and the key SADS kept for it; its past runs stay |
| POST | `/providers/{id}/models` | Add or replace a model: `{"name", "capabilities", "rank", "max_output_tokens", "context_window", "input_per_mtok", "output_per_mtok"}` (both prices or none) |
| DELETE | `/providers/{id}/models/{model}` | Remove a model (a name with `/` is fine). The last model cannot be removed |
| PUT | `/providers/routing` | `{"strategy", "preferences", "require_verified"}` (any of them) |
| GET | `/scheduler` | Running or not, paused or not (by whom, since when), concurrency, the scheduler processes seen in the last 24 hours |
| POST | `/scheduler/pause`, `/scheduler/resume` | Start no new task / start them again; work in progress is never stopped |
| PUT | `/scheduler/concurrency` | `{"value": 1..16}` or `{"value": null}` for the default |
| POST | `/scheduler/start` | Start a scheduler next to the API when none is running (409 otherwise) |
| POST | `/providers/{id}/resume` | End a provider's pause now; returns `{"woken": n}`, the tasks that were waiting for it |
| GET | `/roles` | Roles a plan can use (name, title, description, read-only) |
| GET | `/notifications` | Webhooks (name, kind, reference, events, projects, on/off, last delivery or last error, `waiting`: notices waiting to be sent again), groups and kinds, message language, where links point. Never an address |
| POST | `/notifications/webhooks` | `{"name", "kind", "url" or "url_ref", "events", "projects", "signing_key"}`. A `url` is checked (`https://`) and kept in the OS keychain |
| PATCH | `/notifications/webhooks/{name}` | `{"enabled", "events", "projects"}` (any of them), and a new address: `url` (kept in the OS keychain) or `url_ref`, not both |
| DELETE | `/notifications/webhooks/{name}` | Remove it, and the address SADS stored for it |
| POST | `/notifications/webhooks/{name}/test` | Send a test notice now: `{"ok": true}` or `{"ok": false, "error": "..."}` |
| PUT | `/notifications/settings` | `{"language": "en" or "fr", "dashboard_url": "..." or null}` |
| POST | `/alerts/prometheus` | For an Alertmanager (`webhook_configs`, format version 4): each alert, at most 50 per call, becomes a `monitoring.alert` event that the webhooks pass on ([Observability](observability.md#alerts-to-your-team)). Returns `{"received": n}` |
| POST | `/providers/{id}/models/{model}/test` | Live check of one model |
| GET | `/knowledge?project=`, `/knowledge/search?q=&project=`, `/knowledge/{id}` | Read, scoped to global plus that project |
| PUT | `/knowledge/{id}` | Edit a lesson |
| POST | `/knowledge/{id}/promote` | Request promotion to global (creates an approval) |
| POST | `/knowledge/reindex?project=` | Re-index |

## Live updates

`WS /api/v1/ws` streams events.

1. Send `{"token": "<token>", "after": <last seq seen>}` as the first message, within a few seconds. The token is never put in the URL. A wrong or missing token closes the socket with code `4401`. Without `after`, the stream starts from the latest event.
2. The server answers `{"type": "ready", "after": <seq>}`, then sends each event as `{"type": "event", "seq", "ts", "topic", "project_id", "payload"}`. Events committed by other processes (the scheduler) are included. To resume after a disconnection, reconnect with the last `seq` you saw.

## Example: a mission from a script

```sh
TOKEN=$(sads token show)
API=http://127.0.0.1:8765/api/v1
H="Authorization: Bearer $TOKEN"

MID=$(curl -s -H "$H" -H 'content-type: application/json' \
  -d '{"goal":"Add a /healthz endpoint with a test"}' \
  $API/projects/shop/missions | jq -r .id)
curl -s -X POST -H "$H" $API/missions/$MID/plan-auto
# ...review the tasks of GET $API/missions/$MID, then:
curl -s -H "$H" -H 'content-type: application/json' -d '{"reason":"looks right"}' \
  $API/missions/$MID/approve
```

The end-to-end test `tests/e2e/test_mission_e2e.py` drives a complete mission through this API and the CLI: planning, approval, verification, delivery approval and delivery.
