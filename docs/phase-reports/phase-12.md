# Phase 12 — Resilience, integration and steering from the dashboard

Date: 2026-12-21 · Result: **passed**

This phase keeps SADS running when a provider runs out of credit or a process stops, makes SADS easier to plug into an existing workflow, and lets the dashboard steer the scheduler and the providers. It came in two commits: `d95ab10` (resilience, integration, dashboard motion) and the commit that adds this report (steering).

## Delivered

**Resilience (`d95ab10`).**

| Part | Content |
|---|---|
| Supervised `sads up` (`sads/cli_desktop.py`) | A `Supervisor` restarts a child that stops (at most 5 times in 10 minutes), and replaces a reused service that no longer answers its probe (every 15 s). Before this, `sads up` could reuse an outside scheduler and not notice when it died |
| Provider availability (`sads/providers/availability.py`) | Classifies a failure as `credit`, `usage_limit`, `rate_limit`, `outage` or `network`, with a resume time: the reset time the provider gives when there is one, otherwise a default wait. Credit is checked again every 15 minutes. HTTP 402 and credit messages are never retried |
| Provider pauses (`sads/orchestrator/provider_pause.py`) | A paused provider is skipped by the router after the fixed rules. Tasks waiting on it are parked in `retry_wait` with `waiting for provider …` and woken when it resumes, automatically or by `sads provider resume` / `POST /providers/{id}/resume`. A reached daily budget waits until midnight UTC |
| Free interruptions (`sads/orchestrator/recovery.py`) | A run cut off by a crash or a stop does not cost an attempt, up to 3 times per task |
| `sads project check` (`sads/quality/check.py`) | Runs a project's gates (all, or one with `--gate`) outside a mission, for CI. Exit code 0, 1 (a gate failed) or 2 (configuration error) |
| Integration guide | `docs/integration.md` and `docs/fr/integration.md`: GitHub and GitLab CI examples, starting a mission from a script through the API |
| Dashboard motion | Animated counters, sparklines on the overview tiles, an hourly activity chart, notices for paused providers. Animations stop under `prefers-reduced-motion` |

**Steering from the dashboard (this commit).**

| Part | Content |
|---|---|
| Scheduler wish (`sads/orchestrator/control.py`) | Pause, resume and a concurrency limit (1 to 16), stored as events (`scheduler.paused`, `scheduler.resumed`, `scheduler.concurrency`) so every scheduler process reads the same wish at its next maintenance. A paused scheduler finishes the runs in progress and starts no new one |
| API (`sads/api/routes/control.py`) | `GET /scheduler`, `POST /scheduler/pause`, `POST /scheduler/resume`, `PUT /scheduler/concurrency`, `POST /scheduler/start` (409 when a scheduler is already alive; log in `SADS_HOME/logs/scheduler.log`) |
| Provider settings (`update_provider`, `PATCH /providers/{id}`) | Enable or disable a provider, set or remove its daily budget. The YAML is edited, validated, backed up to `.bak` and replaced atomically. A running scheduler reloads the file when its modification time changes, and keeps the last valid configuration if the file is broken |
| CLI | `sads scheduler status/pause/resume/concurrency`, `sads provider set <id> --enable/--disable --budget N --no-budget` |
| Dashboard | A scheduler card (state, slots, start, pause, resume, concurrency) on the overview and the settings page; a switch and a budget form per provider |
| Diagnosis | `sads doctor` warns when the scheduler is paused; `sads status` says who paused it |

## Verification (actual output)

Python suite, with both commits:

```
685 passed, 6 deselected, 1 warning in 684.17s (0:11:24)
```

The warning is the `httpx` deprecation notice from `starlette.testclient`, as in phase 10.

Static checks:

```
All checks passed!
231 files already formatted
Success: no issues found in 106 source files
```

Dashboard type check, build and browser tests:

```
✓ built in 398ms
  26 passed (1.0m)
```

`d95ab10` alone had 678 passed and 25 Playwright tests passed.

Real installation: on the C++ worked example, `sads project check` ran the four gates in the declared order and all passed.

## Behaviour verified by tests

- `tests/unit/test_supervisor.py` and `tests/e2e/test_up.py`: a stopped child is restarted, a dead reused service is replaced, the restart limit stops the loop.
- `tests/unit/test_availability.py`: each kind of failure, reset times given as text or as an epoch.
- Dispatch tests: a provider out of credit is paused, its tasks wait and resume; a reached budget waits until the next UTC day.
- Crash recovery tests: interruptions are free up to the limit, then cost an attempt.
- `tests/integration/test_project_check.py`: exit codes, one gate, order of gates.
- `tests/integration/test_control.py`: pause and resume through the API and the scheduler, concurrency limits and refusals, start refused when a scheduler is alive, provider changes written, validated and reloaded, unknown provider refused.
- Playwright: a paused provider explained and resumed; the scheduler paused, resumed and limited, a provider switched off and on, a budget set, from the dashboard.

## Failures during the phase

- **Gates in alphabetical order.** On the C++ example, `build` ran before `configure`. Fixed in `cf1154d`, before this phase: gates run in declaration order.
- **Existing tests changed by the new behaviour.** A rate limit now parks the task as `waiting for provider fake: rate limited` instead of a plain retry; a crash costs no attempt, so the attempts expected in crash recovery went from 2 to 1; the "attempts exhausted" test was split in two.
- **Playwright under load.** A run made while the full pytest suite was running failed "a waiting task names what it waits for, in French too": `locator.selectOption: Test timeout of 30000ms exceeded` while waiting for the language selector. Run alone, all 26 tests passed. Same cause as in phase 11; not proven.
- **Dashboard details.** The CSS class `grow` was already used by the layout (renamed `bar-grow`); an entry animation with `fill-mode: both` blocked hover transforms (now `backwards`); the provider switch was too slow for Playwright while waiting for the server, so it now updates at once and rolls back on error.

## Not done

- **No webhook notifications** (Slack, Teams). Discussed, not built.
- **Provider settings from the dashboard are limited** to enabling and the daily budget. Models, commands and keys are still edited in `providers.yaml`.
- **Real credit exhaustion was not reproduced** with a paid provider. The classification is tested on recorded messages and HTTP codes.
