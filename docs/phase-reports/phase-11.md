# Phase 11 — Ease of use and dashboard

Date: 2026-12-20 · Result: **passed**

This phase makes SADS easier to start and to follow. It came in three commits: `5669733` (starting SADS), `d35852e` (dashboard), and the commit that adds this report (French documentation).

## Delivered

**Starting SADS (`5669733`).**

| Part | Content |
|---|---|
| `sads up`, `sads down` (`sads/cli_desktop.py`) | Starts what is not already running: the API with the dashboard, and the scheduler. Waits for `/livez`, then opens the dashboard signed in. Ctrl+C or `sads down` stops only the processes it started, recorded in `SADS_HOME/up.pid` with their creation time |
| `sads open`, `POST /api/v1/auth/exchange` (`sads/security/login_codes.py`) | A sign-in link with a one-time code: 256 bits, valid 60 s, used once. Only its SHA-256 is stored, and the claim is an atomic rename. The URL never carries the API token |
| `sads doctor` (`sads/ops/doctor.py`) | Read-only diagnosis: installation, providers (command on `PATH`, models verified, budgets), services, and work that waits on someone. Each finding comes with the command that fixes it. Exit code 1 when a check fails |
| `sads service install/uninstall/status` (`sads/ops/service.py`) | Start at logon without admin rights. On Windows, a scheduled task `ONLOGON` with `RL LIMITED`; on Linux, a systemd user unit |
| `sads project templates`, `sads project init` (`sads/projects/templates.py`, `templates/`) | `static-web` and `python-package` templates. Never overwrites a file, validates the rendered configuration, commits only the template's files |

**Dashboard (`d35852e`).**

| Part | Content |
|---|---|
| Start page | Readiness checks, project choice, goal → mission and proposed plan |
| Projects page | Create from a template (`POST /projects/init`, `GET /templates`), show the configuration as applied, reload |
| Mission page | Progress bar, dependency graph coloured by task state, plan editor before approval |
| Plan editing (`replace_plan`, `PUT /missions/{id}/plan`) | Human only, only in `awaiting_plan_approval`. Refused once any task has a run, a gate result or an approval. Checked like any plan, recorded in the audit chain |
| Preview (`sads/api/routes/preview.py`) | A link signed with HMAC-SHA256, valid 15 minutes, for one commit. Files are read from Git objects, never from a worktree. `..`, `.git` and backslashes are refused, files are limited to 10 MB. The CSP sandboxes the page and allows no scripts, connections or forms |
| Live views | The agent at work on the task page, refreshed every 2 s; agents working now on the overview |
| Costs page | Daily spend chart and a meter per daily budget (warning above 80 %, "reached" at 100 %, with the state also in words) |
| Notifications | Opt-in desktop notifications while the tab is hidden; count of unseen events in the tab title |
| `GET /roles` | The dispatchable roles, for the plan editor |

**French documentation (this commit).** `docs/fr/README.md` (index), `docs/fr/tutoriel-site-vitrine.md` (the worked example, in French) and `docs/fr/guide-utilisateur.md` (the user guide, in French). Every dashboard label they cite was checked against the French strings in `dashboard/src/i18n.ts`.

## Verification (actual output)

Python suite, after the dashboard changes:

```
637 passed, 6 deselected, 1 warning in 618.96s (0:10:18)
```

The warning is the `httpx` deprecation notice from `starlette.testclient`, as in phase 10.

Static checks:

```
All checks passed!
217 files already formatted
Success: no issues found in 101 source files
```

Dashboard build and browser tests:

```
✓ built in 400ms
  22 passed (30.6s)
```

The server log during the Playwright run contains a `ConnectionResetError: [WinError 10054]` from asyncio's proactor on Windows, raised when the browser closes a connection. No test failed.

Real installation: `sads doctor` reported 0 failures and 2 warnings (a model not yet verified, a plan awaiting approval). Both are true.

## Behaviour verified by tests

- `tests/unit/test_login_codes.py`: codes expire, are used once, are stored only as hashes; a concurrent claim succeeds once.
- `tests/integration/test_api.py`: the exchange returns the token with `Cache-Control: no-store`, and 401 for a bad, reused or expired code.
- `tests/integration/test_doctor.py`: each check, including budgets at 80 % and 100 % and tasks stuck for more than 2 hours.
- `tests/integration/test_templates.py`: rendering, refusal to overwrite, commit of the template's files only, registration.
- `tests/unit/test_service.py`: the exact `schtasks` and `systemctl` commands, through a recording runner.
- `tests/e2e/test_up.py`: real processes for `up`, `open` and `down`, the log file, and the stop sequence.
- `tests/integration/test_api_dashboard_tools.py`: plan editing and its refusals, preview signature, expiry, path traversal, CSP, templates and roles through the API.
- Playwright: sign-in link, start page, projects and templates, progress, graph and sandboxed preview, plan editor, costs, live agent, notifications.

## Failures during the phase

- **WebSocket test.** In the first full run, `test_api_observe.py::test_socket_streams_events_from_the_database` failed once. It passed three times on its own and in the final full run above. It was not changed in this phase. Load is the likely cause; it is not proven.
- **Playwright under load.** A run made while the full pytest suite was running failed the "requeueing a task" test on its 5 s timeout. Run alone, all 22 tests passed.
- **Dashboard styling.** Inline styles are blocked by the dashboard's own CSP, and `<meter>` cannot be coloured reliably. Charts and meters are therefore drawn in SVG with attributes.

## Not done

- **The real start-at-logon entry was not created on this machine.** `sads service install` was tested with a recording runner only, so that the host's task scheduler was not changed.
- **The `python-package` template's gates were not run in the tests.** Its configuration is validated, but `uv run pytest`, `ruff` and `mypy` were not run on a generated project.
- **Reference documentation stays in English.** Only the index, the tutorial and the user guide exist in French.
