# Phase 13 — Team notifications (webhooks)

Date: 2026-12-21 · Result: **passed**

SADS can now post a short message to a team chat (Slack, Microsoft Teams, Discord) or to any program when a person is needed, a mission ends, or work stops. Webhooks are managed from the dashboard or the CLI.

## Delivered

| Part | Content |
|---|---|
| Configuration (`sads/notify/config.py`) | `SADS_HOME/config/notifications.yaml`: message language, where links point, webhooks (name, kind, address reference, events, projects, on/off, signing key for `json`). An address is only an `env://` or `secret://` reference. Groups `needs_you`, `finished`, `problems`. Saved atomically, previous file kept as `.bak`, nothing written when invalid |
| Messages (`sads/notify/messages.py`) | Event → notice: title, one sentence, project, link to the dashboard page, in English or French. Goals and titles shortened to 200 characters; transcripts, diffs, tool output and error text are never sent |
| Formats and sending (`sads/notify/send.py`) | Slack, Teams (Adaptive Card), Discord (mentions off), JSON with `X-SADS-Event` and optional `X-SADS-Signature: sha256=…` (HMAC-SHA256 of the body). `https://` only, or `http://` to the loopback. 3 attempts for network errors, 429 (honouring `Retry-After` up to 30 s) and 5xx; no retry on other 4xx. Errors name the HTTP status or the kind of network error, never the address |
| Relay (`sads/notify/relay.py`, table `notification_cursors`, migration `0007`) | Runs next to the scheduler in `sads run`, every 10 s. Per-webhook cursor, moved in the same write transaction that reads the events, so a notice is sent at most once even with several schedulers. A new webhook starts at the newest event. Events older than 24 h are skipped. At most 20 notices per round and webhook, then "N more". A missing address keeps the events waiting. Failures are kept on the cursor and recorded as `notify.failed` |
| API (`sads/api/routes/notify.py`) | `GET /notifications`, `POST/PATCH/DELETE /notifications/webhooks…`, `POST /notifications/webhooks/{name}/test`, `PUT /notifications/settings`. An address sent by the dashboard is checked, then kept in the OS keychain as `webhook-<name>`; it is never returned |
| CLI (`sads/cli_notify.py`) | `sads notify list/add/test/enable/disable/remove` |
| Dashboard (`dashboard/src/webhooks.tsx`) | Settings → Team notifications: message language, table with last delivery or error, switch, **Send a test**, **Remove**; form to add one (the address field is cleared after adding), with where to find the address in each service. EN and FR |
| `sads doctor` | A webhook whose last delivery failed is a warning; a broken `notifications.yaml` is a failure |
| Documentation | `configuration.md` section 10 (Docker becomes 11), `api.md`, user guide EN/FR, integration guide EN/FR (signed JSON and how to check the signature), ARCHITECTURE, READMEs |

## Verification (actual output)

Python suite:

```
703 passed, 6 deselected, 1 warning in 599.58s (0:09:59)
```

The warning is the `httpx` deprecation notice from `starlette.testclient`, as in phase 10.

Static checks:

```
All checks passed!
242 files already formatted
Success: no issues found in 114 source files
```

Dashboard build and browser tests, run twice:

```
✓ built in 434ms
  27 passed (1.1m)
  27 passed (58.5s)
```

## Behaviour verified by tests

- `tests/integration/test_notify.py` (17 tests). Deliveries go to a real HTTP server on 127.0.0.1 (`tests/helpers/webhook.py`):
  - the file refuses literal addresses, unknown events, a signing key outside `json`, bad and duplicate names; saving keeps `.bak` and refuses a duplicate;
  - only `https://` or loopback `http://`;
  - notices in English and French, shortened goals, the reason text of a blocked task not sent, links to the mission, task, providers or costs page;
  - each service's body;
  - a new webhook skips history; each notice is sent once; the HMAC signature matches the bytes received;
  - groups and project filters;
  - 503 retried 3 times then recorded (event and status) without the address, not sent again; 404 not retried; 429 then 200 delivered and the error cleared;
  - a network error names no address; a missing `env://` keeps the events until it is set;
  - a burst of 25 gives 19 notices and "6 more notices"; events older than 24 h are skipped;
  - a disabled webhook or a broken file sends nothing;
  - the API: 401 without token, refused addresses never reach the keychain, the address is never returned nor written to the file, test success and failure, switch, language, removal deletes the keychain entry;
  - the CLI from `add` to `remove`;
  - `sads doctor`: OK, then WARN after a failed delivery, FAIL for a broken file.
- `tests/e2e/test_notify_e2e.py`: a real `sads run` process, a registered project, a mission and a plan created with the CLI. The scheduler posts "[calc] Plan ready for approval" with the link to the mission, and `sads notify list` shows it was sent.
- Playwright: add a webhook from Settings (an `http://` address to another host is refused), the address never shown, a test delivered to a receiver on the server, switch off, French messages, removal. The e2e server uses an in-memory keychain, so the browser test never writes to the real one.

## Failures during the phase

- **Test data.** The test helper created the project twice (unique `repo_path`); the expected message for the signing-key check did not match the quotes in the real message; the e2e plan used the role `backend` instead of `backend-engineer`. All three were mistakes in the tests.
- **e2e receiver.** In the dashboard test server, the receiver's context was garbage-collected and closed it, so the test notice was refused and retried for about 5 s. The server now keeps a reference to it.
- **Two existing browser tests were fragile, and failed in this phase's first full run:**
  - "security shows an intact chain" clicked a link named "Security" anywhere on the page; the Overview timeline also had a `security-auditor` task link at that moment. All 17 menu clicks now go through the main menu.
  - "notifications can be switched on" used `check()` on a checkbox that changes only after the browser's permission promise; it now clicks and waits for the state.

## Not done

- **No real Slack, Teams or Discord channel was used.** The bodies follow each service's documented webhook format and are checked in tests against a local receiver, not against the services themselves.
- **Delivery is at most once.** A notice whose 3 attempts failed is lost for that webhook; the failure is visible, and programs that need everything read `/api/v1/events`.
- **Without a running scheduler, nothing is sent.**
- **The address of an existing webhook cannot be changed from the dashboard.** Remove it and add it again, or change the `env://` variable or keychain entry.
