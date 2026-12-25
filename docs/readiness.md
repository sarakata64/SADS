# Production-readiness assessment — SADS 0.1.0

Date: 2026-12-20

This document says what SADS can be trusted with today, on what evidence, and what is missing. "Verified" means a test in the repository exercises it; the phase reports hold the actual outputs.

## Verdict

**Ready for:**
- one developer;
- running SADS on their own machine (Windows 11 or Linux) or in its Docker image;
- their own repositories;
- supervising missions through the dashboard and approving deliveries.

Missions run end to end:
- with a scripted model, through every interface and across a hard crash;
- with the real Claude Code CLI.

**Not ready for:**
- several users sharing one installation;
- exposure on a network without a reverse proxy;
- fully unattended operation on code or models you do not trust, unless gates and SADS itself run in containers.

## By area

| Area | Status | Evidence | Gaps |
|---|---|---|---|
| Task engine (state machine, DAG, leases, priorities, concurrency) | Verified | Exhaustive transition tests; cycle detection; scheduler tests (phases 2–3) | — |
| Crash recovery | Verified | Hard kill of a real scheduler process mid-task. The next one recovers the task and the agent resumes its conversation (phase 9 end-to-end; phases 3 and 5) | — |
| Worktree isolation and parallel tasks | Verified | Parallel agents on real repositories, conflict resolution, Windows lock retries (phase 5); overlap measured end to end (phase 9) | — |
| Quality gates | Verified | Host and Docker gates; skipped is never passed; logs hashed. Gate by-products cannot leak into review or commits (phase 9 fix) | Docker gates are network-less by default since 0.1.0: a project whose Docker gates download dependencies must set `network: true` |
| Independent review | Verified | Different model preferred and checked; a review that modifies files is discarded; blocking findings fail the attempt (phase 6; live in phase 9) | Review quality depends on the model |
| Delivery and approvals | Verified | Delivery needs gates passing on the exact integration commit plus a human approval naming it; refused when anything moved (phases 6 and 9) | SADS never pushes; pushing stays manual |
| Policy enforcement | Verified | Per-tool tests; the real hook under a fake and the real Claude Code (live); the `sads_agent` executor | A filter, not a sandbox: see [security](security.md) |
| Secrets | Verified | Reference-only config, keychain, masking in gate logs, built-in scanner in gates | The API token is a file, not in the keychain (by design, for headless use) |
| Audit | Verified | Hash chain with tamper detection (phase 6); intact after restore and after concurrent backups (phase 10) | — |
| Providers | Partly verified | Contract tests for the OpenAI-compatible, Anthropic and Gemini adapters and for the CLI runtimes. Live: Claude Code (phases 4 and 9). The built-in agent loop works over real HTTP against a scripted OpenAI-compatible server (phase 9) | Only Claude Code has been verified live on this machine. Run `sads provider test` for each other provider. Gemini thought signatures in multi-turn tool use are not handled |
| Knowledge | Verified | Scoped FTS5 with cross-project leak tests (search, API, prompts, injection attempts) (phase 8) | Keyword search only, no embeddings |
| Monitoring | Verified | Metrics, heartbeats, `/health` services (phase 8). Charts page, Prometheus endpoint, Grafana dashboard and alert rules (phase 14). Alerts reach the webhooks through the Alertmanager; the whole Docker stack is started and checked by a test (phase 15) | The observability stack was tested on Windows with Docker Desktop only |
| Dashboard | Verified | 29 Playwright scenarios on the real API (phases 7–15) | Tested on Chromium only |
| API | Verified | Token on every endpoint, WebSocket in-band auth, strict CSP; OpenAPI document checked against the code (phase 10) | Plain HTTP; no rate limiting; one token, full rights |
| Installation | Verified | `install.ps1` on a clean copy of the tree, with isolated uv tools and `SADS_HOME`, twice (upgrade in place keeps the token). `install.sh` in a fresh `python:3.12-slim` container. Refusal when uv is missing (phase 10) | macOS not tested. The scripts never install prerequisites |
| Docker image | Verified | Built from the tree; runs non-root; init, serve, dashboard, project registration, mission creation, healthcheck and in-container backup (phase 10) | No Claude Code or other agent CLI in the image. Repositories mounted from Windows need `safe.directory` |
| Backup and restore | Verified | Round trip into another home with path rewriting; consistent snapshots under concurrent writes. Refusals: tampering, zip-slip, newer schema, running scheduler, open database, existing data without `--force` (phase 10) | Only the built-in SQLite database. Keychain secrets are not backed up |
| License | MIT | `LICENSE`, declared in `pyproject.toml` | — |
| Documentation | Done | Installation, user guide, API, security, operations, architecture, phase reports; reference in English and French | — |

## Measured results

| Check | Result |
|---|---|
| Default test suite | See the [phase 10 report](phase-reports/phase-10.md): unit, integration and end-to-end, with line coverage of `sads` above 90 % |
| End-to-end mission (scripted model, real processes, kill and recovery) | About 70 s, passes |
| Live mission (Claude Code: haiku codes and plans, sonnet reviews) | Passes; $0.04 for planning, two tasks and two reviews |
| Static checks | `ruff` and `mypy --strict` clean |

## Known risks and recommended mitigations

1. **Agent-written code runs on the host** when gates or allowed commands run tests.
   - Mitigation: Docker gates, or SADS in its container, for untrusted work.
2. **Provider behaviour drifts** (CLI flags, API changes, model quality).
   - Mitigation: `sads provider test` after every update, and the live tests (`uv run pytest -m live`).
3. **SQLite under heavy parallelism.**
   - The default concurrency is 2, and leases plus `BEGIN IMMEDIATE` keep writes consistent.
   - Many schedulers or high concurrency increase contention. A server database is not supported yet.
4. **Single-user security model.**
   - Anyone with the token, or with the OS account, has full control.
   - Keep the API on loopback, protect the account, and rotate the token if it may have leaked.
5. **Costs.**
   - Each provider has a daily budget (`daily_budget_usd`), and the router stops using a provider that reached it.
   - Set budgets before running long missions.

## Before relying on it for real work

- [ ] Run `sads provider test` for every provider you declared.
- [ ] Review each project's gates: they are the acceptance contract.
- [ ] Set `classification`, and `allowed_providers` where needed.
- [ ] Use Docker gates for projects with untrusted dependencies or model output.
- [ ] Schedule `sads backup create` and copy the backups off the machine.
- [ ] Run `sads audit verify` periodically.
