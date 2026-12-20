# Phase 6 — Quality gates, review, approvals and audit

Date: 2026-12-20 · Result: **passed**

## Delivered

| Module | Content |
|---|---|
| `sads/quality/gates.py` | `GateRunner`. It runs a gate's argv on the host or in Docker (`--network none` unless the gate needs the network) with a timeout, then records the command, exit code, duration, full log and log SHA-256. A missing tool gives `skipped`. Gate `env` entries pass a host variable (`NAME`) or resolve a reference (`NAME=env://X`, `NAME=secret://n`), and every injected value is masked in the log |
| `sads/quality/secrets_scan.py` | Built-in secret scanner: provider key formats, private keys and tokens, plus literal credential assignments above an entropy threshold. Placeholders and SADS references are ignored. Findings name file, line and kind, never the value. `sads:allow-secret` exempts a line |
| `sads/orchestrator/quality.py` | `GatingStage` (secret scan + required gates on the task's exact head commit; the worktree must be clean and unmoved). `ReviewStage` (independent `code-reviewer` run, read-only, JSON verdict; prefers a model that did not write the code). `verify_mission` (gates re-run on the integration commit in a detached checkout) |
| `sads/orchestrator/delivery.py` | Delivery refuses an integration commit without passing mission-level gate evidence |
| `sads/orchestrator/dispatch.py` | A refused command flagged `needs_approval` becomes an `Approval` request (`destructive_command` / `secret_access`). Approved commands reach later runs of the task through `RunPolicy.approved_commands` |
| `sads/security/policy.py` | `approved_commands`: an exact approved command lifts only the refusals marked `needs_approval`. Pushing, publishing, ref/branch administration and root deletion are no longer approvable for an agent |
| `sads/vcs/integration.py` | `verification_checkout`: a detached checkout of one commit, separate from the integration worktree |
| CLI / API | `sads mission verify`, `sads audit verify` (exit code 2 when broken). `POST /missions/{id}/verify`, `GET /audit/verify`. `sads run` now runs `READY`, `GATING`, `REVIEW` and `INTEGRATING` |
| Migration `0005` | `gate_results.mission_id` (named foreign key + index); `gate_results.task_id` becomes nullable |

## Behaviour verified by tests

- **Gates.**
  - A passing gate records its log, and the stored SHA-256 matches the file.
  - A failing gate reports its exit code and log tail.
  - A missing tool is `skipped` and never counts as passed. A timeout fails.
  - Injected values are masked in the log; undeclared host variables never reach the gate.
  - A bad secret reference fails the gate.
  - A real Docker gate (`alpine:latest`) ran without network: it read the mounted worktree, and its network request failed as required.
- **Secret scan.**
  - Thirteen detection and exemption cases.
  - Only the change is scanned: a secret already on the base branch does not block a task.
  - A committed `.env` is reported; binary files are skipped.
- **Pipeline through the scheduler** (real `sads_agent` loop on scripted models, real gates, real git).
  - A wrong first attempt failed the `unit` gate, and the second attempt's prompt contained `gate 'unit' failed (exit code 1)`. The task reached `DONE` at attempt 2 with passing evidence at its head commit.
  - A blocking review finding failed the attempt. The next prompt quoted the verdict and each finding, and the second review approved.
  - With two providers, the reviewer was a different model from the author. With one, the review ran and was flagged `independent_model: false`.
  - A reviewer that rewrote `src/app.py` through the shell had its review discarded, and the worktree was restored to the reviewed commit.
  - An invalid verdict fails the attempt.
  - A committed AWS-format key failed `secret-scan` before review. The error names `src/app.py:2` and never the value.
  - Analysis tasks skip gates and review. Gating refuses a worktree whose HEAD moved after the run.
- **Approvals for refused commands.**
  - `git reset --hard HEAD` refused twice created one pending `destructive_command` approval; `git push` created none.
  - After a human approval, exactly that command is allowed. `HEAD~3`, `git push`, `sudo`, and paths outside the worktree stay refused even when listed.
- **Delivery.**
  - Delivery before verification is refused, through the core, the CLI and the API (400).
  - `sads mission verify` re-ran `secret-scan` and the project gate on the integration commit.
  - A new commit on the integration branch requires a new verification.
  - A secret on the integration branch blocks delivery.
  - The phase-5 pipeline now uses the real gate stage, and its delivery goes through verification.
- **Audit.** `sads audit verify` and the API report an intact chain. After a row is edited in the database, both report the break at that row (`first_broken_seq`).

## Verification (actual output)

```
$ uv run pytest -q --cov=sads
541 passed, 1 deselected, 1 warning in 472.93s (0:07:52)
TOTAL 5580 statements, 449 missed, 92 %
  sads/quality/gates.py 98 % · secrets_scan.py 96 % · orchestrator/quality.py 94 %
$ uv run ruff check . && uv run ruff format --check .
All checks passed! / 158 files already formatted
$ uv run mypy
Success: no issues found in 83 source files
```

The deselected test is the live Claude Code test from phase 4; it was not re-run in this phase.

## Defects found and fixed

1. **SADS references flagged as secrets.** `api_key: "env://OPENAI_API_KEY"` was reported as a hard-coded key by the new scanner, which would block every project that follows SADS's own configuration advice. References are now exempt.
2. **Approvable pushes.** The policy flagged `git push`, publishing, ref administration and root deletion as `needs_approval`. With approvals now unlocking commands, that would have let a human approval hand an agent a push. Only SADS pushes or publishes, so these are no longer approvable. The phase-4 tests that asserted the old flag were updated.
3. **Gate evidence could not express mission-level results.** `gate_results.task_id` was mandatory, so re-runs on an integration commit could not be stored. Migration 0005 adds `mission_id`.

## Known limitations

- The API token is still a file in `SADS_HOME/config` (mode 0600 on POSIX; on Windows, protected by the user profile ACL), not in the OS keychain. Provider and gate secrets do use the keychain. Moving the token is deferred to phase 10 packaging.
- `sads mission verify` is manual (CLI/API). The scheduler does not run it automatically when a mission completes.
- An approved command is unlocked only for the next attempts of the same task, and only as the exact string the agent first ran.
- The secret scanner is pattern-based. It does not replace `gitleaks` or a SAST tool, which a project can declare as gates.
- Review quality depends on the model. SADS guarantees that a review runs, its independence when a second model is available, and that the reviewer cannot change the code. It cannot guarantee that the review is good.
