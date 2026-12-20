# Phase 10 — Packaging and readiness

Date: 2026-12-20 · Result: **passed**

## Delivered

| Part | Content |
|---|---|
| `sads/ops/backup.py`, `sads backup create/verify/restore` | Backup of `SADS_HOME` and restore from it; behaviour summarised below and described in the [operations guide](../operations.md) |
| `scripts/install.ps1`, `scripts/install.sh` | Check Git 2.40+, uv and Node 22+ (the dashboard is skipped without Node). Install `sads` as an editable uv tool with Python 3.12, build the dashboard, run `sads init` and `sads health`. Never install prerequisites; safe to re-run (upgrade in place). `.gitattributes` keeps `.sh` in LF and `.ps1` in CRLF |
| `docker/Dockerfile`, `docker/compose.yaml`, `.dockerignore` | Multi-stage image: dashboard built with Node 22, runtime on Python 3.12-slim with git and uv 0.13. Non-root user (uid 10001), data in `/data`, healthcheck on `/api/v1/health`. The compose file runs `init`, `api` (published on 127.0.0.1 only) and `scheduler` on a shared volume |
| `sads/api/export.py`, `docs/api/openapi.json` | OpenAPI document generated from the code; a test fails when the committed one is stale |
| Documentation | `docs/installation.md`, `user-guide.md`, `api.md`, `security.md`, `operations.md` and `readiness.md`. README with status, quick start and links. ARCHITECTURE.md updated (layout, data, technology table) |
| `packaging` pytest marker | Install and Docker tests, excluded by default: `uv run pytest -m packaging` |

**Backups.**
- What goes in:
  - the database, copied through SQLite's online backup API (consistent while the API and the scheduler write);
  - `config/`, `logs/`, `runs/` and `transcripts/`;
  - a manifest with the schema revision and the SHA-256 of every file.
- What stays out: the API token, worktrees, locks and older backups.

**Restore.**
- It refuses each of these cases before touching anything:
  - an archive that does not match its manifest, or a file whose hash differs;
  - a member that escapes the target directory;
  - a schema newer than this SADS;
  - a running scheduler;
  - a database still open by another process;
  - existing data, unless `--force` is given. With `--force`, existing data is moved aside, never deleted.
- It then checks the database's integrity, rewrites stored paths to the new `SADS_HOME`, migrates the schema and verifies the audit chain.

## Changes found while writing the documentation

Writing the docs meant checking every claim against the code. Three mismatches turned up:

1. **Docker gates had network access by default.** `GateSpec.network` defaulted to `True`, while ARCHITECTURE.md and the phase 6 report stated `--network none` unless the gate asks for the network. The documented, safer behaviour is now the code. The default is `False`, and the unit test now asserts it on a gate that does not set the field. Projects whose Docker gates need the network must set `network: true`.
2. **The token module's docstring was wrong.** It announced a move to the keychain that was never made. It now states the actual design: a file, kept out of backups. The phase 6 report and ARCHITECTURE.md already said so.
3. **ARCHITECTURE.md listed TanStack Query for the dashboard,** which never used it. Corrected.

## Verification (actual output)

```
$ uv run pytest -q --cov=sads
sads\ops\backup.py                                                          223     16    93%
TOTAL                                                                      6634    513    92%
586 passed, 6 deselected, 1 warning in 834.69s (0:13:54)
$ uv run ruff check . && uv run ruff format --check .
All checks passed!
195 files already formatted
$ uv run mypy
Success: no issues found in 94 source files
$ uv run pytest -m packaging tests/packaging -q
....                                                                     [100%]
4 passed in 340.87s (0:05:40)
```

- The 6 deselected tests are the 2 `live` tests (last run in phase 9, both passing) and the 4 `packaging` tests, run separately above.
- The warning is the Starlette deprecation notice about `httpx` in `fastapi.testclient`, a third-party module.
- No container or volume created by the tests remained afterwards (checked with `docker ps -a` and `docker volume ls`).

## Behaviour verified by tests

**Backup and restore (`tests/integration/test_backup.py`, 7 tests)**
- **Round trip into another `SADS_HOME`.**
  - The project, the run and the gate result are restored.
  - The transcript and gate-log paths are rewritten to the new home, and the files exist.
  - The audit chain verifies (5 events).
  - `providers.yaml` is restored; the API token is not, so a new, different one is created.
- **Consistency.** Three backups taken while another thread appends audit events all restore with an intact chain.
- **Refusals.**
  - A modified member, an extra member, four path-escape names (`../`, `config/../../`, `C:/`, `worktrees/`), a newer schema and a non-zip file are all refused. Nothing is written outside the target.
  - Existing data is refused without `--force`. With `--force` it is moved to `backups/pre-restore-*`, and the restored database lacks the event written after the backup.
  - A fresh scheduler heartbeat is refused.
  - On Windows, a database held open by another process is refused, and nothing is moved.
- **CLI round trip.** `create`, `verify` and `restore` work; a second restore and a missing file are refused, with exit code 1.

**`install.ps1` (Windows, clean copy of the tree, isolated uv tool directories and `SADS_HOME`)**
- The script reports success and warns that the tool directory is not on `PATH`.
- The dashboard is built, and `sads.db` and the token exist. `sads version` prints `0.1.0`.
- The installed `sads serve` answers `/health` with the token and `401` without it, and serves the dashboard with its CSP.
- A second run (`-NoDashboard`) succeeds and keeps the token.
- With git but no uv on `PATH`, the script stops with "uv is required" and creates nothing.

**`install.sh` (fresh `python:3.12-slim` container, unprivileged user, git and uv added first, no Node)**
- The script reports that the dashboard is skipped, installs SADS, and `sads version` prints `0.1.0`.
- A second run succeeds, and `sads health` shows `schema: 0006 (head 0006)`.

**Docker image**
- It is built from the tree and initialised on a fresh volume. It runs as uid 10001.
- `/health` returns `ok` with the token and `401` without it; the dashboard is served with `nosniff`.
- A mounted repository is registered and a mission created through the API.
- The declared healthcheck reaches `healthy`, and `sads backup create` / `verify` work inside the running container.

**OpenAPI.** The committed `docs/api/openapi.json` equals the document generated from the code.

## Failures during the phase

- **First packaging run.** A lint error in the new test (`SIM112`) stopped it before any test ran. Fixed.
- **Second packaging run.** 3 passed and the `install.ps1` test failed: the installation succeeded, but the freshly installed `sads serve` did not answer within 60 s.
  - Started by hand from the same installation, it was up in about a second. The cause is the first, cold start after installing: no precompiled bytecode, and the antivirus scanning every new file.
  - The test now allows 180 s and keeps the server output for diagnosis. It then passed, in 79 s for the whole test.

## Not done

- **macOS is not tested.** `install.sh` is POSIX and should work there.
- **No signed or published release.** The image is built locally; nothing was pushed to a registry.
- **License: none chosen yet.** The repository is public but carries no license file. The owner must choose one.
