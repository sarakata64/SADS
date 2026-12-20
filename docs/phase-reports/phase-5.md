# Phase 5 — Integration, parallelism, resume and locks

Date: 2026-12-20 · Result: **passed**

## Delivered

| Module | Content |
|---|---|
| `sads/vcs/integration.py` | Mission integration branches, per-mission merges in a dedicated worktree (`--no-ff`, aborted cleanly on conflict), sync of a task branch with its base, conflict-marker detection, delivery by fast-forward of the default branch |
| `sads/vcs/locks.py` | Cross-process file lock (`O_CREAT|O_EXCL`, owner = worker id). It breaks a lock only when the owner is provably dead, or after six hours. Windows delete/open races are handled |
| `sads/vcs/git.py` | Git commands are retried when another process briefly holds a git lock file |
| `sads/vcs/worktree.py` | Per-repository lock around worktree `add`/`prune`/`remove`; commits conclude an in-progress merge |
| `sads/orchestrator/integrate.py` | The `INTEGRATING` stage: merge into the integration branch, `task.integrated` event, worktree removal, `DONE` |
| `sads/orchestrator/dispatch.py` | Integration branch creation, sync before each run (conflicts listed in the prompt), resume of interrupted runs, scope check limited to the task's own changes, conflict-marker check, failure of code tasks that change nothing. Git work moved out of the database transaction |
| `sads/orchestrator/recovery.py` | Stops an orphaned agent process tree, only when pid and start time match the launch record |
| `sads/orchestrator/delivery.py` | Human-only approval decisions (audited), delivery requests bound to the exact commit, delivery after approval |
| CLI / API | `sads mission deliver`, `sads approval list/approve/reject`; `GET /approvals`, `POST /approvals/{id}/approve|reject`, `POST /missions/{id}/deliver`. `sads run` now also runs the `INTEGRATING` stage |
| Migration `0004` | `approvals.mission_id` (named foreign key), `missions.delivered_commit`, `missions.delivered_at` |

## Behaviour verified by tests

- **Full pipeline through the scheduler.** Four tasks ran: two in parallel on the same line of the same file, one independent, and one dependent.
  - The agents really ran in parallel: at least two model requests were in flight at once.
  - The second port task to integrate hit a real conflict. Its retry received the conflict in its prompt, resolved it, and integrated.
  - The dependent task received its prerequisite's handoff.
  - Every task reached `DONE` and the mission `COMPLETED`. Worktrees were removed, and the integration branch holds all changes without conflict markers.
  - `main` stayed untouched until delivery.
- **Delivery.**
  - The first `deliver` creates a pending approval. A non-human actor cannot approve it.
  - After a human approval, `deliver` fast-forwards `main` and the user's clean checkout. The audit chain verifies, and a second delivery is refused.
  - An integration commit added after the approval requires a new approval.
  - A rejected request leaves `main` untouched.
  - A dirty checkout is refused and its local edit is preserved. A target that moved is refused. A target that is not checked out is moved by `update-ref`.
- **Git integration.**
  - Independent merges succeed, and a repeated merge is recognised as already merged.
  - A conflict is aborted cleanly (integration worktree clean, branch unchanged).
  - Sync leaves the conflict for the agent and reports it again while unresolved.
  - After resolution the merge succeeds with the resolved content.
- **Locks.** Covered: exclusivity, release never removing another owner's lock, the lock of a dead process broken, another host's lock kept until stale, and a lock held by a live process in another process blocking until the holder is killed.
- **Resume.** An interrupted Claude Code run is resumed with `--resume <same session>`. An interrupted `sads_agent` run replays its transcript (`system, user, assistant, tool, user`).
- **Orphans.** Recovery killed the recorded orphan process. A bystander process with the same kind of command line but a different start time was left running.
- **No fake completion.** A code task whose agent says "All done" without changing anything ends in `NEEDS_HUMAN`, and its summary is quoted in the error.
- **Interfaces.** The CLI and API flows for request → approve → deliver, double approval refused (409), and unknown approval (404).

## Verification (actual output)

```
$ uv run pytest -q --cov=sads
499 passed, 1 deselected, 1 warning in 411.40s (0:06:51)
TOTAL 5014 statements, 421 missed, 92 %
$ uv run ruff check . && uv run ruff format --check .
All checks passed! / 150 files left unchanged
$ uv run mypy
Success: no issues found in 78 source files
```

The deselected test is the live Claude Code test from phase 4. Wall times on this machine vary a lot between runs, with the same tests: a cold start is slow. For example, a 4-test file took 66 s on its first run and 5.3 s on the next.

## Defects found and fixed

1. **Dispatch held the database write lock during git work.** Worktree creation and sync ran inside a `BEGIN IMMEDIATE` transaction. All dispatches were serialised, and other workers' heartbeats waited. The parallel test exposed it: at most one model request was in flight. Routing now reads in one session, git runs outside any transaction, and a short write transaction records the run.
2. **Concurrent worktree administration.** `git worktree prune` could run while another task's `worktree add` was in progress. These operations are now serialised per repository with a lock file. Creating the integration branch tolerates a concurrent creation.
3. **A code task could finish without changing anything.** An agent whose writes were all refused still called `finish`, and the task reached `DONE` (found when a test script answered with the wrong script). Code tasks now need a change to proceed.
4. **Scope check after a sync.** After merging the integration branch into a task branch, the diff from the task's original base included other tasks' files, which would have been flagged as out of scope. The check now diffs from the merge base with the integration branch.
5. **In-progress merges.** A commit while a merge was in progress could leave `MERGE_HEAD` dangling when the resolution matched `HEAD`. Commits now always conclude a merge in progress. A merge interrupted by a crash in the integration worktree is aborted before the next merge.

## Known limitations

- The gate and review stages are still stand-ins in tests. The real gate runner, review and gate re-run on the integration commit before delivery come in phase 6. Until then, `sads run` stops tasks at `GATING`.
- Pushing to a remote is not implemented. Delivery moves the local default branch only.
- A conflict in a file outside the resolving agent's write scope cannot be resolved by that agent. The task ends in `NEEDS_HUMAN`.
