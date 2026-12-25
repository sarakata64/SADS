# Phase 16 — Mission queue and missions proposed from a specification

Date: 2026-12-25 · Result: **passed**

A project of any size is a series of missions: each starts from the result of the one before, because delivery fast-forwards the default branch. Until now a person created, planned and launched each one by hand. This phase adds:

- a **mission queue** per project: goals that become missions one after another, each once the one before is delivered or cancelled;
- **roadmaps**: the Project Manager reads a specification of the repository and proposes the ordered list of missions, which a person edits and approves into the queue.

No human step is removed: every plan and every delivery still waits for approval, and approving a roadmap starts no agent work by itself.

## Delivered

| Part | Content |
|---|---|
| Data (`mission_queue`, `roadmaps`, migration 0009) | `QueuedMission`: position, title, goal, `waiting`/`started`, the roadmap it came from, the mission it became. `Roadmap`: document path, instructions, `planning`/`proposed`/`approved`/`rejected`/`failed`, proposal, error, run, decision |
| Queue (`sads/orchestrator/queue.py`) | `add_goals`, `edit_item` (goal, title, place), `remove_item`, `queue_state` (waiting, started, the open mission that holds it, scheduling paused). `start_next` creates the mission only when the project has no mission that is neither delivered nor cancelled, inside `BEGIN IMMEDIATE`. `QueueRunner` runs next to the scheduler and the webhook relay in `sads run` (so in `sads up` and the dashboard's **Start the scheduler**), every 10 s: it starts what can start, then has the Project Manager plan it. Paused scheduling pauses the queue. A planning cut short by a stop sets the mission back to draft |
| Roadmaps (`sads/orchestrator/roadmap.py`) | The document must be a file inside the repository (no `..`, no absolute path, no `.git`, at most 2 MB). The Project Manager runs read-only (`planner.run_read_only`, run purpose `roadmap`) with a prompt that explains how missions run, asks for self-contained goals that cite the document's sections, the document's phases and language, and leaves out work already done. One retry with the validation error. Proposal: summary and at most 60 missions (title, goal, phase). Edit, approve (audited, appended to the queue) or reject. A request left in `planning` by a dead process is set aside after two hours |
| Planner | The read-only run is now `run_read_only`, shared by mission planning and roadmaps. When no provider can run the Project Manager (all paused, none allowed for the project), planning now records `mission.planning_failed` and leaves the mission a draft, instead of raising without a trace; a roadmap is marked `failed` |
| API (`sads/api/routes/queue.py`) | `GET/POST /projects/{ref}/queue`, `PATCH/DELETE /queue/{id}`, `GET/POST /projects/{ref}/roadmaps` (202, runs in the background), `GET/PUT /roadmaps/{id}`, `POST /roadmaps/{id}/approve`, `/reject` |
| CLI (`sads/cli_queue.py`) | `sads queue list/add/move/remove` (`add --file`: one goal per paragraph); `sads roadmap propose/show/export/edit/approve/reject` |
| Notifications | `roadmap.proposed` in the **needs_you** group, `roadmap.failed` in **problems**, EN and FR, linking to the queue page. Queued missions already notify through `mission.plan_ready` |
| Dashboard (`pages/Queue.tsx`, `pages/Start.tsx`) | The **Start** page has two tabs after the project choice: **One mission** (as before) and **Several missions, one after another** (`#/queue/<project>`), so the menu has one entry to launch work. That tab shows what the next mission waits for (with a link) or that scheduling is paused; waiting goals numbered, with move up/down, edit, remove; several goals at once, one per paragraph; missions already started with their status. **Missions from a specification**: the document's path and instructions, then the proposal, in the order the missions will run (titles and goals editable, missions moved up or down or removed) to approve into the queue or reject. Events of the queue and roadmaps are described in the activity feeds. EN and FR |
| Dashboard fixes | The **Missions & tasks** and **Start** pages offered archived projects for a new mission (the first one by default), which the API then refused: they offer only active projects now. The provider **In use** switch is disabled while its change is sent. Two quick flips could reach the server out of order, or the reload after the first could undo the second on screen |
| Documentation | User guide (EN, FR): "Several missions in a row: the queue". Configuration (EN, FR): command options, notification groups. API (EN, FR). ARCHITECTURE: domain model, orchestration, dashboard |

## Verification (actual output)

Python suite:

```
729 passed, 8 deselected, 1 warning in 468.02s (0:07:48)
```

The warning is the `httpx` deprecation notice from `starlette.testclient`, as before.

Static checks:

```
All checks passed!
264 files already formatted
Success: no issues found in 122 source files
```

Dashboard build and browser tests. Fifteen full runs were made during the phase. The last two, after the fixes below, the archived-project scenario and the merge of the queue into the Start page:

```
✓ built in 460ms
  31 passed (1.1m)
  31 passed (1.2m)
```

Runs 12 and 13 failed in the queue scenario after the merge: the test looked for the project list by its exact label, which on the Start page also holds the options' text. It now finds it by role.

## Behaviour verified by tests

`tests/integration/test_queue.py` (11 tests):

- the queue starts one mission at a time; a draft, a mission waiting for its plan's approval and an older mission created by hand all hold it; delivery or cancellation lets the next start; paused scheduling stops it;
- waiting goals are moved, reworded and removed; a started goal cannot be changed; an archived project takes no goal;
- the runner, with a scripted model: the first mission is planned and waits for approval; nothing else starts; after delivery the second starts; a planning that fails twice leaves a draft and holds the queue;
- a planning cut short (the scheduler stopping) leaves a draft;
- the document path: backslashes accepted, `..`, absolute paths, drive letters, missing files, directories and `.git` refused;
- a roadmap with a scripted model: one rejected answer then a valid one; the prompt carries the document and the instructions; read-only tools only; runs recorded with purpose `roadmap`; the notice title and link; edit, approve into the queue with the roadmap id, audit entry; a decided roadmap cannot change;
- a roadmap that gets no valid answer is `failed` with a French notice; a new request may follow; a request stuck in `planning` for two hours is set aside;
- without any allowed provider: the roadmap is `failed`, and a queued mission stays a draft with `mission.planning_failed` recorded;
- the API end to end (proposal in the background, edit refused when invalid, approval, add, move, refused short goal, remove, 404, 401);
- the command line (`queue add --file`, `move`, `remove`, `list`, `roadmap show/export/edit/approve`, refused second approval).

Playwright, "an archived project is not offered for a new mission": after archiving one, it is missing from the project lists of Missions & tasks, Start and Mission queue.

Playwright, "goals wait in the mission queue, and a roadmap from a specification joins it", reached through the Start page's second tab: the queue of a project whose missions are not delivered says what it waits for; two goals added at once, reordered, retitled, one removed; a document outside the repository refused; a proposal reordered, edited, trimmed and approved, then found at the end of the queue with its roadmap id.

## Failures during the phase

- **A role name that does not exist** (`technical-writer`) in the first draft of a test plan: the planner rightly refused it. The test now uses `documentation-agent`.
- **SQLite snapshots in a test.** The command-line test read the queue, let the CLI change it, then read again in the same transaction and saw the old order; then it could not write ("database is locked"). The test now ends its transaction before reading again and before writing, as CLAUDE.md requires for code.
- **A missing provider left no trace.** While writing the browser test, a roadmap request on a project with no usable provider stayed `planning` forever; mission planning had the same blind spot. Both now record the failure (see Delivered).
- **Browser tests, first full runs:**
  - run 1: the very first click of the suite (**Connect**) waited 30 s for the button to become stable, and the run stopped. The button is never disabled and has no endless animation; the next six runs did not show it. The cause is not known; it is recorded here as seen;
  - run 3: the provider switch test failed ("clicking the checkbox did not change its state"): the dashboard bug fixed above;
  - run 6: the Charts hover check did not find "running" in the tooltip. Cause: the test hovered the last 15-minute interval, but when the clock passes a quarter hour between the server's start and the test, the running run is in the interval before. The test now hovers the last few intervals. This is the instability noted in phase 15.

## Not done

- **No real model has proposed a roadmap yet.** The roadmap and the queue were exercised with a scripted model only. The quality of a proposal (how the Project Manager splits a real specification) is to be judged on a first real use.
- A queue does not reorder or pause per project; pausing the scheduler pauses every queue.
- The queue does not retry a mission whose planning failed: it waits for a person, who can plan it again from the mission page or cancel it.
