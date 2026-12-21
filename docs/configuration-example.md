# Worked example: configure SADS and build a static website, step by step

This tutorial takes you from a fresh installation to a delivered website. Every step gives the command to type and explains what it configures. The example project is a showcase site for **Atelier Lumière**, a fictional photo studio. Its stack is plain HTML and CSS, with no framework.

The commands are for **Windows PowerShell**. On Linux, use the same `sads` commands; only the paths and the shell syntax differ. The example uses `C:\work\my-site` for the project; use any folder you like.

For the full list of settings, see the [Configuration reference](configuration.md). This page shows them in use.

| Step | You configure | File or command |
|---|---|---|
| [1](#1-install-and-check) | The installation | `install.ps1`, `sads health` |
| [2](#2-declare-the-model-provider) | The models | `providers.yaml` |
| [3](#3-create-the-project-repository-and-its-gate) | The acceptance contract | A gate script |
| [4](#4-describe-the-project-to-sads) | The project | `.sads/project.yaml` |
| [5](#5-register-the-project) | — | `sads project add` |
| [6](#6-start-the-services-and-open-the-dashboard) | — | `sads up` |
| [7](#7-create-a-mission-and-get-a-plan) | The work to do | `sads mission create`, `plan-auto` |
| [8](#8-approve-the-plan-and-follow-the-work) | — | Approval, then monitoring |
| [9](#9-change-a-setting-while-sads-is-running) | Changes on the way | Reload or restart |
| [10](#10-verify-and-deliver) | — | `verify`, `deliver`, approval |
| [11](#11-go-further-skills-and-project-knowledge) | Agents' know-how | Skills, `.sads/knowledge/` |

---

## 1. Install and check

```powershell
git clone https://github.com/sarakata64/SADS.git
cd SADS
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

The script installs the `sads` command, builds the dashboard and runs `sads init`. That creates `SADS_HOME` (`%LOCALAPPDATA%\SADS` by default): the database, the API token and the configuration folder. See [Installation](installation.md) for the details.

Check the result:

```powershell
sads version
sads health
```

`sads health` must report `ok` for the database, the schema and the disk. If `sads` is not found, run `uv tool update-shell` and open a new terminal.

## 2. Declare the model provider

SADS does not include any model. You declare yours in `<SADS_HOME>\config\providers.yaml`. This example uses the Claude Code CLI already installed and signed in on the machine. Any other provider works the same way (see [Providers](providers.md)).

```powershell
claude --version                 # the CLI must work on its own first
sads provider init-claude        # adds a provider with id "claude"
notepad "$env:LOCALAPPDATA\SADS\config\providers.yaml"
```

Edit the file to choose the models and a daily budget:

```yaml
providers:
  claude:
    type: claude_code
    description: Claude Code CLI installed on this machine
    command: claude
    daily_budget_usd: 3.0          # past $3 a day, the router stops using this provider
    models:
      sonnet:                      # writes the code (best rank)
        capabilities: [long_context]
        rank: 10
      haiku:                       # reviews the code: a different model gives an independent review
        rank: 20
```

- **`rank`**: lower is preferred. For each task, the router takes the best-ranked model that has every capability the role needs.
- **Two models**: the reviewer prefers a model other than the author's. With a single model, the review still runs, on the same model.
- **No key in this file.** Claude Code uses its own sign-in. An HTTP provider takes `api_key: env://VAR` or `secret://name` (stored with `sads secret set name`), never the key itself.

Check the provider:

```powershell
sads provider list               # providers, models, last verification
sads provider test claude        # a real call: a few tokens, a few cents at most
```

> The scheduler (`sads run`, which `sads up` starts) reads `providers.yaml` **once, when it starts**. After editing it, restart it.

## 3. Create the project repository and its gate

> **Shortcut.** Steps 3, 4 and 5 can be done in one command, from the `static-web` template, which contains the gate and the configuration shown below:
>
> ```powershell
> sads project init C:\work\my-site --template static-web --description "Showcase website for Atelier Lumière, a photo studio in Lyon. Warm and professional tone."
> ```
>
> It creates the folder and the git repository, writes the files, commits them and registers the project. Edit `.sads\project.yaml` afterwards to add your own instructions, then commit and reload (step 9). The steps below do the same by hand and explain each part.

A project is a Git repository. SADS only accepts a task when the project's **gates** pass on its commit, so the gate is the first thing to write: it is the contract the agents must meet.

```powershell
mkdir C:\work\my-site
cd C:\work\my-site
git init -b main
mkdir site, tools, .sads
```

> **This script belongs to this example, not to SADS.** SADS does not require Python or HTML. A gate is any command that succeeds when the work is acceptable: `pytest`, `npm test`, `ctest`, `dotnet test`, `cargo test`… A plain HTML site has no test tool of its own, so this example writes a small checker; a project in another language uses its usual build and test commands. See [What a gate can be](configuration.md#what-a-gate-can-be), and the [C++ example](configuration-example-cpp.md) for a project without any script.

Create a placeholder home page, `site\index.html`:

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="Atelier Lumière, photo studio. Coming soon.">
  <title>Atelier Lumière</title>
</head>
<body>
  <h1>Atelier Lumière</h1>
  <p>Site under construction.</p>
</body>
</html>
```

Then the gate, `tools\check_site.py`. It uses only the Python standard library. For every page it checks the doctype, `lang`, a unique `<title>`, the viewport and description metas, exactly one `<h1>`, `alt` on images, no CDN assets, and that internal links are not broken. It exits with code 0 when everything passes and 1 otherwise.

<details>
<summary>tools/check_site.py (complete script)</summary>

```python
"""Quality gate for the static site: structure, accessibility basics and links.

Usage: python tools/check_site.py site
Exit code 0 when every page passes, 1 otherwise (each problem is printed).
"""

from __future__ import annotations

import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse


class Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.lang = ""
        self.title = ""
        self.in_title = False
        self.viewport = False
        self.description = False
        self.h1 = 0
        self.images_without_alt = 0
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self.in_title = True
        elif tag == "meta" and a.get("name") == "viewport":
            self.viewport = True
        elif tag == "meta" and a.get("name") == "description" and a.get("content"):
            self.description = True
        elif tag == "h1":
            self.h1 += 1
        elif tag == "img" and "alt" not in a:
            self.images_without_alt += 1
        for attr in ("href", "src"):
            if attr in a and tag in ("a", "link", "script", "img", "source"):
                self.links.append(a[attr])

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data


def check(root: Path) -> list[str]:
    problems: list[str] = []
    pages = sorted(root.rglob("*.html"))
    if not (root / "index.html").is_file():
        problems.append("index.html is missing")
    titles: dict[str, Path] = {}
    for page in pages:
        rel = page.relative_to(root)
        text = page.read_text(encoding="utf-8")
        if not text.lstrip().lower().startswith("<!doctype html>"):
            problems.append(f"{rel}: missing <!doctype html>")
        p = Page()
        p.feed(text)
        if not p.lang:
            problems.append(f"{rel}: <html> has no lang")
        if not p.title.strip():
            problems.append(f"{rel}: no <title>")
        elif p.title.strip() in titles:
            problems.append(f"{rel}: same <title> as {titles[p.title.strip()]}")
        else:
            titles[p.title.strip()] = rel
        if not p.viewport:
            problems.append(f"{rel}: no viewport meta")
        if not p.description:
            problems.append(f"{rel}: no meta description")
        if p.h1 != 1:
            problems.append(f"{rel}: {p.h1} <h1> (exactly one expected)")
        if p.images_without_alt:
            problems.append(f"{rel}: {p.images_without_alt} <img> without alt")
        for link in p.links:
            url = urlparse(link)
            if url.scheme in ("http", "https"):
                if link.startswith(("http://", "https://")) and page.suffix == ".html":
                    if any(cdn in url.netloc for cdn in ("cdn", "googleapis", "unpkg")):
                        problems.append(f"{rel}: external asset {link} (serve it locally)")
                continue
            if url.scheme in ("mailto", "tel") or not url.path:
                continue
            target = (page.parent / url.path).resolve()
            if url.path.endswith("/"):
                target = target / "index.html"
            if not target.exists():
                problems.append(f"{rel}: broken link {link}")
    return problems


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    problems = check(root)
    pages = len(list(root.rglob("*.html")))
    for problem in problems:
        print(f"FAIL {problem}")
    print(f"{pages} pages checked, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
```

</details>

Try the gate yourself before handing it to agents:

```powershell
python tools\check_site.py site      # expected: "1 pages checked, 0 problems", exit code 0
```

Also break a page on purpose (remove the `<h1>`, add a link to a missing page) and check that the gate fails with exit code 1. A gate that never fails protects nothing.

## 4. Describe the project to SADS

Create `.sads\project.yaml`. It is committed with the code: anyone who clones the project gets the same contract.

```yaml
version: 1
name: my-site
description: Static showcase website (HTML, CSS, a little JavaScript, no framework).
classification: internal        # public | internal | confidential | local-only
default_branch: main
protected_branches: [main]      # delivery to main needs your approval
stacks: [static-web]

# The acceptance contract: a task is done only if these pass on its commit.
gates:
  site-check:
    command: [python, tools/check_site.py, site]
    timeout_s: 120

# Where each role may write in this project.
write_scopes:
  frontend-engineer: ["site/**"]
  documentation-agent: ["README.md", "docs/**"]

allowed_providers: [claude]     # only these providers may work on this project
max_parallel_tasks: 2           # at most 2 tasks of this project at once

# Added to every agent's prompt for this project. Any language works.
instructions: |
  Showcase website for "Atelier Lumière", a photo studio in Lyon.
  Warm and professional tone. Static pages in site/, one shared stylesheet
  site/css/style.css, no framework and no CDN.
  No real photos are available: use CSS gradients or simple hand-written SVG,
  with alternative text.
  Every page must pass: python tools/check_site.py site
  If you link to a page of the site that does not exist yet, create it right
  away as a minimal but valid placeholder (shared layout, one h1, proper title
  and meta description): that page's own task will replace it.
```

What each part controls:

| Key | Effect in this example |
|---|---|
| `classification` | `internal` allows every provider type. `confidential` would allow only self-hosted or local models, `local-only` only local ones |
| `protected_branches` | SADS never writes to `main` on its own. Delivery asks for your approval |
| `gates` | Every task commit must pass `site-check`. A task that breaks the site is retried with the gate's output in its prompt |
| `write_scopes` | The frontend agent can only write under `site/`. A change elsewhere fails the attempt |
| `allowed_providers` | Restricts the project to the `claude` provider |
| `instructions` | The project's context, added to every agent's prompt |

The last paragraph of `instructions` is there for a reason. The gate rejects broken links. Without that paragraph, the task that builds the menu would link to pages that other tasks have not built yet, and it would fail. The instructions and the gates must not contradict each other.

Commit everything: SADS reads the configuration and starts its branches from the default branch.

```powershell
git add .
git commit -m "Placeholder page, quality gate and SADS configuration"
```

## 5. Register the project

```powershell
sads project scan C:\work\my-site    # read-only: detected stacks and proposed configuration
sads project add C:\work\my-site     # registers the project with the committed .sads/project.yaml
sads project list
sads project show my-site            # the configuration SADS will apply
```

`sads project add` has two other modes. `--accept-proposal` uses the scan's proposal as is. `--config file.yaml` uses a file you reviewed, and `--write-config` also writes it into the repository.

## 6. Start the services and open the dashboard

```powershell
sads up --max-concurrency 2
```

`sads up` starts the API with the dashboard and the scheduler (agents, gates, review, integration), then opens <http://127.0.0.1:8765> in your browser, **already signed in**. Keep this terminal open: Ctrl+C stops everything it started.

`--max-concurrency` is the number of tasks run at once across all projects. Its default comes from `SADS_MAX_CONCURRENCY` (2).

Later, to open the dashboard again in a new tab, run `sads open`: its sign-in link works once, for 60 seconds. You can also sign in by hand with the token:

```powershell
sads token show | Set-Clipboard  # copies the token; paste it into the sign-in field
```

The token is kept in the tab's session storage only. Choose **Français** or **English** at the bottom left. On the **Overview** page, every line of the Health card must be `ok`.

> **Two terminals instead.** `sads up` runs the same two processes you can start yourself: `sads serve` (API and dashboard) and `sads run --max-concurrency 2` (scheduler).
>
> **Start at logon.** `sads service install` starts `sads up` in the background at each logon. `sads down` stops it.

## 7. Create a mission and get a plan

A mission is a goal for a project. You state it in plain words. On the dashboard, the **Start** page does this step for you: it checks that a provider and the scheduler are ready, then asks for the project and the goal. From the terminal:

```powershell
sads mission create my-site "Build the showcase website: home, services, portfolio, about and contact pages, responsive, with a shared stylesheet"
```

The command prints the mission id. Let the Project Manager role propose a plan:

```powershell
sads mission plan-auto <mission-id>
sads mission show <mission-id>
```

`plan-auto` runs read-only: it reads the repository and proposes tasks, but changes nothing. Its cost appears on the **Costs** page. The mission then waits in `awaiting_plan_approval`, and **nothing runs** until you approve.

A typical plan for this goal has six tasks:

| Task | Role | Depends on |
|---|---|---|
| Shared stylesheet, responsive menu, footer and home page | `frontend-engineer` | — |
| Services page | `frontend-engineer` | base |
| Portfolio page | `frontend-engineer` | base |
| About page | `frontend-engineer` | base |
| Contact page | `frontend-engineer` | base |
| Final review (consistency, accessibility, gate) | `code-reviewer`, `kind: analysis` | the four pages |

**Writing the plan yourself.** If you prefer, attach your own plan while the mission is still a draft, instead of running `plan-auto`. Save it as `plan.yaml` (outside the project, or in a folder the gate does not check):

```yaml
summary: Shared base first, then four pages in parallel, then a review.
tasks:
  - key: base
    role: frontend-engineer
    title: Shared stylesheet, responsive menu, footer and home page
    spec: >
      Create site/css/style.css and rewrite site/index.html with the shared layout:
      header with a responsive menu (Home, Services, Portfolio, About, Contact),
      main content, footer with address and opening hours.
    acceptance_criteria:
      - every page linked from the menu exists (placeholders are fine)
      - python tools/check_site.py site passes
  - key: services
    role: frontend-engineer
    title: Services page
    spec: site/services.html with portraits, weddings and corporate shoots, and indicative prices.
    depends_on: [base]
  - key: contact
    role: frontend-engineer
    title: Contact page
    spec: site/contact.html with a mailto form, opening hours and address.
    depends_on: [base]
  - key: review
    role: code-reviewer
    title: Final review of the site
    kind: analysis
    depends_on: [services, contact]
```

```powershell
sads mission plan <mission-id> plan.yaml
```

Every plan field is described in the [Configuration reference](configuration.md#4-mission-plan).

**Editing the proposed plan.** On the mission page, **Edit the plan before approving it** lets you change a task's title, instructions, role, kind or prerequisites, remove a task or add one. The edited plan is checked like any plan before it replaces the proposed one. Once a task has started, the plan can no longer be edited: cancel the mission (`sads mission cancel <mission-id>`) and create a new one.

## 8. Approve the plan and follow the work

Read the plan, then approve it, either:
- on the dashboard: **Missions & tasks** page, open the mission, then **Approve plan**;
- or from the terminal:

```powershell
sads mission approve <mission-id> --reason "Plan reviewed"
```

The plan approval is done on the mission itself. It never appears on the **Approvals** page.

For each task whose prerequisites are done, the scheduler takes these steps:
1. It prepares a separate worktree and branch.
2. The agent works under the SADS policy: it cannot write outside its scope, push, or read secrets.
3. SADS commits the agent's work, then runs the `site-check` gate on that commit.
4. A `code-reviewer` agent reviews the diff, on `haiku` here.
5. SADS merges the task into the mission's integration branch.

Follow the work on the dashboard:

| Page | Shows |
|---|---|
| Overview | Key figures, a live timeline of agent sessions, tasks by state, recent events in plain words |
| Missions & tasks | Progress bar, the plan as a dependency graph coloured by state, the mission's agent sessions on a timeline, each task's state. A task page shows its agent at work, live |
| Runs | Each agent session: model, duration, tokens, transcript |
| Quality | Gate results and their logs (the evidence of each attempt) |
| Costs | Today's spending against each daily budget, spending per day, details per model |

Or from the terminal:

```powershell
sads mission show <mission-id>
sads task list --mission <mission-id>
sads task show <task-id>             # state, attempts, branch, last error
```

**When a task fails**, it is retried automatically. The gate output or the review findings go into the next prompt. The delay before each retry doubles (`--retry-base-seconds`, 30 s by default). After its last attempt (`max_attempts`, 3 by default), the task goes to `needs_human`. Read its last error with `sads task show`, fix the cause (often the instructions or the gate), then:

```powershell
sads task requeue <task-id> --reason "Instructions clarified"
```

## 9. Change a setting while SADS is running

Not every setting is read at the same moment:

| You changed | Do this |
|---|---|
| `.sads/project.yaml` (gates, scopes, instructions) | Commit it, then reload the project (below). No restart needed |
| `.sads/knowledge/*.md` | Commit it, then `sads knowledge reindex --project my-site` |
| `providers.yaml` | Restart the scheduler: Ctrl+C in the `sads up` terminal (or `sads down`), then `sads up` again. Interrupted tasks are recovered |
| A role (`agents/*.md`) or a skill (`skills/*/SKILL.md`) | Restart both processes: Ctrl+C, then `sads up` |
| A `SADS_*` environment variable | Restart the process that uses it |

To reload a project, click **Reload** on its row of the dashboard's **Projects** page (**Configuration** shows what SADS applies). From a script, use the API:

```powershell
$token = sads token show
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/v1/projects/my-site/reload `
  -Headers @{ Authorization = "Bearer $token" }
```

Tasks that are already running keep the configuration they started with. The next tasks get the new one.

## 10. Verify and deliver

When every task is done, the mission is `completed`. Your `main` branch has **not** changed yet: the work is on the integration branch.

```powershell
sads mission verify <mission-id>     # runs every gate again on the integration commit
sads mission deliver <mission-id>    # creates an approval request for that exact commit
```

Approve the delivery on the dashboard's **Approvals** page, which shows the diff, or from the terminal:

```powershell
sads approval list --pending
sads approval approve <approval-id> --reason "Site reviewed"
sads mission deliver <mission-id>    # fast-forwards main to the approved commit
```

Before approving, look at the site itself: on the mission page, **Preview the result** gives a link (valid 15 minutes) that opens `site/index.html` from the integration commit, with its stylesheet and images. Scripts do not run in the preview.

Then look at the result and publish it yourself. SADS never pushes.

```powershell
cd C:\work\my-site
git log --oneline -5
python tools\check_site.py site
start site\index.html                # open the site in the browser
git push                             # only if you have a remote and are satisfied
```

Delivery is refused if the gates have not passed on the integration commit, if the approval names a different commit, if `main` has moved since the mission started, or if your checkout has uncommitted changes.

## 11. Go further: skills and project knowledge

**Skills** are know-how shared by all projects. Each one is a file `skills/<name>/SKILL.md` in the SADS checkout, given to the roles that list it. SADS ships a `static-website` skill, already listed by the `frontend-engineer` role. To add your own:

```powershell
mkdir skills\brand-voice
notepad skills\brand-voice\SKILL.md
```

```markdown
---
name: brand-voice
description: Writing web copy for small businesses.
---
# Brand voice

- Short sentences, active voice, no jargon.
- One call to action per page, at the end of the main content.
```

Then add `brand-voice` to the `skills:` list at the top of `agents\frontend-engineer.md`, and restart SADS (Ctrl+C, then `sads up`). A skill that is listed but does not exist is silently ignored, so check the spelling.

**Project knowledge** stays in one project. Add Markdown files under `.sads\knowledge\` in the project repository:

```powershell
cd C:\work\my-site
mkdir .sads\knowledge
notepad .sads\knowledge\studio.md      # address, opening hours, services, prices...
git add .sads\knowledge
git commit -m "Studio facts for the agents"
sads knowledge reindex --project my-site
sads knowledge search "opening hours" --project my-site   # what an agent will receive
```

Agents get the relevant passages in their prompt. Use project knowledge for facts about this project. Use a skill for know-how that applies to many projects.

How roles, skills and the prompt fit together is explained in [Agents, skills and prompts](agents.md).

---

## Troubleshooting

First run `sads doctor`. It checks the installation, the providers, the budgets, the services and the waiting work, and prints the command that fixes each problem.

| Symptom | Cause and fix |
|---|---|
| The dashboard keeps asking for the token | Run `sads open`, or paste the output of `sads token show`, without spaces or line breaks |
| Every task fails on the gate with a broken link | The menu links to pages not built yet. Add the placeholder instruction (step 4), commit, reload |
| A task is `needs_human` | `sads task show <id>` shows the last error. Fix the cause, then `sads task requeue <id>` |
| No task starts after the plan approval | `sads doctor` says why: no scheduler running, daily budget reached, provider command missing... Also check `allowed_providers` |
| A change in `providers.yaml` has no effect | Restart the scheduler (Ctrl+C, then `sads up`) |
| A new skill is not in the prompt | Restart SADS (Ctrl+C, then `sads up`), and check its name in the role's `skills:` list |
| `sads mission deliver` is refused | Run `sads mission verify` first. Commit or stash local changes in the project. Then deliver again |

## Command summary

```powershell
# Install and check
sads health ; sads doctor
sads provider init-claude ; sads provider list ; sads provider test claude

# Project
sads project templates
sads project init <path> --template static-web --description "..."
sads project scan <path> ; sads project add <path> ; sads project show <name>

# Services
sads up --max-concurrency 2      # API + dashboard + scheduler, opens the dashboard signed in
sads open                        # a new signed-in dashboard tab
sads service install             # start at each logon ; sads down to stop

# Mission
sads mission create <project> "<goal>"
sads mission plan-auto <mission-id>      # or: sads mission plan <mission-id> plan.yaml
sads mission show <mission-id>
sads mission approve <mission-id>
sads task list --mission <mission-id> ; sads task show <task-id>
sads task requeue <task-id> --reason "..."

# Delivery
sads mission verify <mission-id>
sads mission deliver <mission-id>
sads approval list --pending ; sads approval approve <approval-id>
sads mission deliver <mission-id>
```
