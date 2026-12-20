# Phase 8 — Knowledge and monitoring

Date: 2026-12-20 · Result: **passed**

## Delivered

| Part | Content |
|---|---|
| `sads/knowledge/store.py` | Scoped knowledge base on SQLite FTS5. It indexes a project's committed `.sads/knowledge/` (default branch only) and the shipped `knowledge/global/`. Search runs one static SQL query whose scope filter allows only `global` plus the current project; user text is reduced to quoted terms. Also: lessons captured on success after a failure, human edits, and promotion to global only through an approval bound to the content hash |
| `knowledge/global/` | Three shipped entries: secrets handling, the git workflow under SADS, and verifying a change |
| `sads/orchestrator/dispatch.py` | The task prompt gets up to three relevant entries from the task's own scope |
| `sads/orchestrator/scheduler.py` | Lesson capture when a task reaches `DONE` after a real failure; a scheduler heartbeat on every maintenance round |
| `sads/orchestrator/delivery.py` | Approving a `knowledge_promote` request applies it, or refuses it if the entry changed |
| `sads/monitoring/metrics.py` | Run success rates and durations by role/provider/model, gate pass rates, queue depth, scheduler status, per-provider status |
| API / CLI | `GET /knowledge`, `/knowledge/search`, `/knowledge/{id}`, `PUT /knowledge/{id}`, `POST /knowledge/{id}/promote`, `POST /knowledge/reindex`, `GET /metrics`; `/health` gains `services`. `sads knowledge search/list/reindex/promote`, `sads metrics`; `sads init` indexes global knowledge. Projects are indexed when added or reloaded |
| Dashboard | Knowledge page (scope selector, search, read-only file entries, lesson editing, promotion, re-indexing) and Monitoring page (services, queue, run and gate statistics), EN/FR |
| Migration `0006` | `knowledge_docs`, the FTS5 table `knowledge_fts`, `scheduler_heartbeats`. Autogenerate ignores the FTS tables, and the drift test uses the same filter |

## Behaviour verified by tests

- **Indexing.** Only files committed on the default branch are indexed; another branch's file and an uncommitted draft are not. Re-indexing reports added/updated/removed/unchanged exactly.
- **No cross-project leaks.** Two projects each hold a document containing the same rare word.
  - **Search:** each project finds only its own document, and a search with no project finds neither.
  - **API listing and search:** each response holds only that project's entries.
  - **Agent prompt:** the real dispatch for a task of project A contains A's entry and nothing from B.
  - **FTS syntax:** five injection attempts (`scope:`, `OR`, `NEAR`, quote breaking, SQL-like text) never return the other project's document.
- **Lessons.**
  - Through the real scheduler pipeline, a task that failed its gate and then passed gets exactly one lesson containing the gate failure. A first-try success gets none.
  - Lessons can be edited and are found by their new content. Repository entries refuse in-place edits.
- **Promotion.**
  - A repeated request returns the same approval. Before approval, the other project cannot see the entry; after it, a global copy is visible to both.
  - An entry edited after the request cannot be promoted: the approval stays pending.
- **Monitoring.**
  - Success rate counts finished runs only, average durations and gate pass rates are exact, and the time window is respected.
  - The scheduler heartbeat is written and refreshed; a stale scheduler is reported with its pid.
  - **Provider status:** a failed verification and all-failed recent runs are both flagged.
  - **`/health`:** it stays `ok` with no scheduler and reports it under `services`, including after a scheduler starts. A broken `providers.yaml` is reported without failing.
- **Dashboard (Playwright, real backend).**
  - **Scope:** global-only shows shipped knowledge. Selecting `shop` shows its entries and its lesson, but never the other project's entries. A search for a word present in both projects finds only `shop`'s.
  - **Editing and promotion:** file entries are read-only; a lesson is edited and saved. Promotion creates an approval that appears on the Approvals page.
  - **Monitoring page:** shows the scheduler as not running (with the `sads run` hint), the provider, the queue, and run and gate statistics.
  - All 12 phase 7 scenarios still pass.

## Verification (actual output)

```
$ uv run pytest -q --cov=sads
575 passed, 1 deselected, 1 warning in 539.86s (0:08:59)
TOTAL 6327 statements, 485 missed, 92 %   (knowledge/store.py 96 %, monitoring/metrics.py 100 %)
$ uv run ruff check . && uv run ruff format --check .
All checks passed! / 175 files already formatted
$ uv run mypy
Success: no issues found in 90 source files

$ cd dashboard && npm run build      # tsc -b: no errors; vite build OK
$ npx playwright test
14 passed (25.2s)
```

The first Playwright run of this phase failed before any test step: Chromium did not start within 30 s, and the browser was force-killed. Nothing in the code changed before the re-run, which passed 14/14. The deselected Python test is the live Claude Code test from phase 4; it was not re-run.

## Defects found and fixed

1. **A dynamic SQL fragment in search.** The first version built the scope placeholders with an f-string (ruff S608). Only generated names were interpolated, but the query is now fully static.
2. **The global README would have been indexed as knowledge.** It is now excluded.
3. Test mistakes, corrected without changing the product:
   - a branch-switch scenario that committed the "uncommitted" draft;
   - a query sample made of one-letter terms, which are ignored by design;
   - a wrong helper signature and a missing token header.

## Known limitations

- Full-text search needs SQLite with FTS5 (bundled with Python's `sqlite3`). Other databases are not supported for knowledge.
- Retrieval is lexical (BM25), not semantic.
- Lessons are recorded from the last failure only, not the whole sequence of attempts.
- Metrics are computed on each request, which is fine at single-user scale; there is no time-series store or alerting.
- Provider health reflects recorded verifications and runs. It is not probed live by `/health`, which would cost money.
