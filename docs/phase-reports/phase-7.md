# Phase 7 — Dashboard

Date: 2026-12-20 · Result: **passed**

## Delivered

| Part | Content |
|---|---|
| `dashboard/` | React 19 + TypeScript (strict, `noUncheckedIndexedAccess`) single-page app built with Vite. Pages: Overview, Projects, Missions & tasks (board, dependencies, task detail), Runs (transcripts), Quality (gate evidence and logs), Security (audit chain and log), Costs, Approvals (preview, approve, reject), Providers, Settings. English and French, with the French dictionary type-checked against the English one. Exact dependency versions, `npm audit`: 0 vulnerabilities |
| `sads/api/routes/observe.py` | `GET /runs`, `/runs/{id}`, `/runs/{id}/transcript`, `/gates`, `/gates/{id}/log`, `/audit`, `/costs`, `/approvals/{id}/preview`, and `WS /ws`. Files are served only from inside `SADS_HOME` |
| `sads/api/app.py` | Serves `dashboard/dist` at `/` when built, with a strict CSP, `nosniff` and `no-referrer` on non-API responses |
| `sads/core/settings.py` | `dashboard_dir` (`SADS_DASHBOARD_DIR`) |
| `tests/e2e/dashboard_server.py` | Playwright's backend: a fresh temporary `SADS_HOME` seeded through SADS's services and state machine, on a real git repository, served by the real API |

## Design decisions

- **Live updates read the database.** The event bus is in-process, but the scheduler (`sads run`) runs in another process, so its commits never reach the API's bus. The WebSocket therefore streams rows of the `events` table by sequence number. Clients resume after a reconnect without losing events.
- **The token is never in a URL.** The WebSocket authenticates with its first message. The dashboard keeps the token in `sessionStorage` and checks it before storing it.
- **Same origin only.** The dashboard is served by the API itself, so no CORS is configured.

## Behaviour verified by tests

Playwright (Chromium) against the real API and the built dashboard:

- A wrong token is refused with a message, and the right one connects with the live indicator on. The page carries the CSP.
- The overview shows health checks, tasks by state and the pending-approval count.
- The language switches to French, survives a reload (`<html lang="fr">`), and switches back.
- **Missions and tasks:**
  - The mission board puts each task in its pipeline column.
  - Dependencies are shown (`Show the new prices ← Update the price API`).
  - The task page shows the last error, the gate results and the gate log content.
- **Live updates:**
  - Requeueing a task from the UI changes its state, and the event arrives live on the overview.
  - An event caused outside the browser (an API call from the test) appears without reloading.
- Runs show the transcript, the refused actions and the cost marked as an estimate.
- **Approvals:**
  - The preview shows the exact command of a command approval, and the stat and diff of a delivery approval.
  - Approving with a reason moves the request to the decided list.
- Security shows the audit chain as intact; the refusals filter hides allowed actions.
- Costs show the total. Providers list the configured model as `unverified`.
- Registering a non-existent repository shows the API's error.
- Disconnecting forgets the token, including after a reload.
- After every test, the browser console had no script error and no CSP violation.

Python:

- **Every observation route** requires the token.
- **Transcripts:** parsed, with non-JSON lines kept as raw, and tail truncation flagged. A row pointing outside `SADS_HOME` gets 404, and the file content is not returned.
- **Gates, audit and costs:** gate list and log; audit filters (decision, paging); costs grouped by day and model with the estimate flag.
- **Approval previews:** the diff a delivery applies, or the exact command.
- **WebSocket:**
  - streams events committed after connecting;
  - resumes from `after` after a reconnect;
  - closes with 4401 for a wrong or missing token or a malformed hello.
- **Static serving:** the dashboard has a CSP without `unsafe-inline`/`unsafe-eval`. API responses get no CSP and still need the token. Path traversal gets 404, and without a build nothing is mounted.

## Verification (actual output)

```
$ uv run pytest -q --cov=sads
554 passed, 1 deselected, 1 warning in 554.52s (0:09:14)
TOTAL 5836 statements, 463 missed, 92 %   (api/routes/observe.py 91 %, api/app.py 100 %)
$ uv run ruff check . && uv run ruff format --check .
All checks passed! / 163 files already formatted
$ uv run mypy
Success: no issues found in 84 source files

$ cd dashboard && npm run build
tsc -b (no errors) · vite build: index.js 256 kB (78 kB gzip), index.css 5.6 kB
$ npx playwright test
12 passed (48.5s)
```

The deselected Python test is the live Claude Code test from phase 4. It was not re-run in this phase.

## Defects found and fixed

1. **A refused token erased its own error message.** The login stored the token before checking it, so the shell mounted, received a 401 and unmounted, and the login came back without the error. The token is now checked first and stored only when accepted. Found by the first Playwright run.
2. **Live updates would have missed the scheduler.** The first design subscribed the WebSocket to the in-process bus. Events from `sads run`, a separate process, would never have arrived. The socket now reads the database.
3. **The e2e fixture would have deleted a caller-given directory.** It removed the parent of the home path it was given. It now creates its own temporary directory and deletes nothing.

## Known limitations

- Providers are listed and tested, but edited in `providers.yaml`, not in the UI.
- An active run's transcript is polled every 2 s, not pushed.
- Each e2e run leaves its temporary `sads-e2e-*` directory behind: Playwright stops the server abruptly on Windows. The ones made during this phase were deleted.
- Tested in Chromium only.
- The knowledge page comes with phase 8.
