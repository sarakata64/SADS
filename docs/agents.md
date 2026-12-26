# Agents, skills and prompts

SADS does not hand a whole project to one AI. It gives each task to an **agent**: a model working under a **role**. The role decides what the agent may do and what it is told. This page covers:
- the roles that ship with SADS;
- the skills that can be attached to them;
- exactly what an agent receives as its prompt;
- how to customise each of these.

| | Where | Shared by |
|---|---|---|
| Roles | `agents/<role>.md` in the SADS checkout | Every project |
| Skills | `skills/<skill>/SKILL.md` in the SADS checkout | Every role that lists them |
| Per-project settings | `.sads/project.yaml` in the project's repository (`instructions`, `write_scopes`, `gates`) | That project only |
| Models | `<SADS_HOME>/config/providers.yaml` ([Configuring providers](providers.md)) | This machine |

**When changes apply.**
- **Roles and skills** are loaded once per process. After editing them, restart `sads run`, plus `sads serve` and any running `plan-auto`. With the install script (editable install), no reinstall is needed.
- **Project settings** are read from the database for every task. After editing `.sads/project.yaml`, reload the project with `POST /api/v1/projects/<name>/reload` (no restart needed). The reload also re-indexes the project's knowledge.

## The 22 roles

| Role | Tools | Writes where | Skills | Produces |
|---|---|---|---|---|
| `project-manager` | read | — | project-analysis | Plans (needs `structured_output`) |
| `software-architect` | read, write | `docs/**`, `adr/**`, `**/*.md` | project-analysis, public-api, post-quantum-crypto | Analysis |
| `backend-engineer` | read, write, shell | everywhere | testing, debugging, fastapi-backend, media-provenance, post-quantum-crypto, saas-security, public-api, billing-subscriptions, gdpr-privacy | Code |
| `frontend-engineer` | read, write, shell | everywhere | testing, debugging, static-website, nextjs-typescript, seo | Code |
| `mobile-engineer` | read, write, shell | everywhere | testing, debugging, flutter-mobile, post-quantum-crypto | Code |
| `database-engineer` | read, write, shell | everywhere | testing, fastapi-backend, gdpr-privacy | Code |
| `ai-engineer` | read, write, shell | everywhere | testing, media-forensics | Code |
| `cryptography-engineer` | read, write, shell | everywhere | testing, post-quantum-crypto, media-provenance, security-review | Code |
| `systems-engineer` | read, write, shell | everywhere | debugging, performance-analysis | Code |
| `network-engineer` | read, write, shell | everywhere | debugging, security-review, post-quantum-crypto | Code |
| `devops-engineer` | read, write, shell | CI files, Dockerfiles, `docker/**`, `scripts/**`, `infra/**`, `infrastructure/**`, `deploy/**`, Markdown | release-management, docker-deploy, post-quantum-crypto | Code |
| `qa-engineer` | read, write, shell | test files only | testing | Code |
| `release-manager` | read, write, shell | changelog, version files, `pyproject.toml`, `package.json`, Markdown | release-management | Code |
| `documentation-agent` | read, write | `docs/**`, `**/*.md`, `README*`, `CHANGELOG*` | aeo, geo | Analysis |
| `seo-specialist` | read, write, shell | public page sources (`**/app/**/*.tsx`, `**/pages/**`, `*.html`), `public/**`, `content/**`, translations, Markdown, `robots.txt`, `llms.txt`, sitemaps | seo, aeo, geo | Code |
| `code-reviewer` | read, shell | — | code-audit | Reviews (needs `structured_output`; independent) |
| `security-auditor` | read, shell | — | security-review, code-audit, media-provenance, post-quantum-crypto, saas-security | Analysis |
| `compliance-reviewer` | read, shell | — | code-audit, gdpr-privacy | Analysis |
| `performance-engineer` | read, shell | — | performance-analysis | Analysis |
| `reliability-engineer` | read, shell | — | debugging, docker-deploy | Analysis |
| `research-agent` | read, web | — | — | Analysis (the only role with web access) |
| `master-orchestrator` | read | — | — | Not dispatched: SADS's orchestrator plays this part itself |

That makes **21 roles that can receive tasks**. The planner chooses among them for each task of a mission: a mission only uses the roles its plan needs.

**"Produces" matters:**
- A **code** task must change the repository. It then goes through gates, review and integration.
- An **analysis** task produces a report (its summary). It skips gates and review, and its summary is passed to the tasks that depend on it.

## Anatomy of a role

`agents/frontend-engineer.md`:

```markdown
---
name: frontend-engineer
title: Frontend Engineer
description: 'Implements user interfaces: components, state, accessibility and tests.'
tools:
- read
- write
- shell
write_scope:
- '**'
skills:
- testing
- debugging
- static-website
- nextjs-typescript
---

# Frontend Engineer

Follow the project's component and styling conventions. ...

## Rules that always apply
- Work only inside the task workspace. ...
```

| Field | Default | Meaning |
|---|---|---|
| `name` | required | Identifier used in plans (`role: frontend-engineer`); lowercase, digits, `-` |
| `title`, `description` | required | Shown to the planner, which picks roles by their description |
| `tools` | `[read]` | Tool categories: `read`, `write`, `shell`, `web`. Anything else is denied by the policy |
| `write_scope` | `[]` | Globs where the role may write. A project can override it per role (`write_scopes` in `project.yaml`) |
| `skills` | `[]` | Skills whose text is added to the prompt |
| `required_capabilities` | `[]` | Model capabilities the role needs, on top of those its tools imply: `write` implies `edit_files`, `shell` implies `run_shell`, `web` implies `web_access` |
| `web` | `false` | Web access (only `research-agent`) |
| `independent` | `false` | Must not run on the model that wrote the work (reviewer) |
| `produces` | `code` | `code` or `analysis` (see above) |
| `dispatchable` | `true` | `false`: never given tasks |

**The prompt.** The Markdown body below the header is the role's system prompt. Every shipped role ends with the same **"Rules that always apply"** section:
- work only in the task workspace;
- never read or print secrets;
- never push, tag, publish or deploy;
- keep changes focused;
- finish with a summary.

These rules guide the model, but they are not what protects you. SADS's policy engine enforces tools, write scopes and forbidden commands whatever the model does ([Security](security.md)).

**Adding a role.**
1. Create `agents/<name>.md` with the header above.
2. Keep the "Rules that always apply" section.
3. Restart `sads run`.

The planner sees the new role in its catalogue at the next planning run.

## Skills

A skill is a short, reusable procedure ("how to test", "how to review security") shared by several roles. It is `skills/<name>/SKILL.md`:

```markdown
---
name: static-website
description: How to build a fast, accessible static website without a framework.
---

# static-website

- Plain HTML5, CSS and, only where it adds something, small vanilla JavaScript. ...
- Run the project's site check gate before finishing and report its output.
```

| Skill | What it teaches | Used by |
|---|---|---|
| `testing` | Find the project's test command, one behaviour per test, test first when fixing a bug, never weaken a test, report the exact command | Most code roles |
| `debugging` | Reproduce, one hypothesis at a time, fix the root cause, keep a regression test | backend-engineer, frontend-engineer, mobile-engineer, network-engineer, reliability-engineer, systems-engineer |
| `code-audit` | Review checklist: correctness, security, maintainability | code-reviewer, compliance-reviewer, security-auditor |
| `security-review` | OWASP-oriented security checklist | cryptography-engineer, network-engineer, security-auditor |
| `performance-analysis` | Measure, locate, then optimise | performance-engineer, systems-engineer |
| `project-analysis` | Understand an unfamiliar repository quickly | project-manager, software-architect |
| `release-management` | Prepare a release safely | devops-engineer, release-manager |
| `static-website` | Accessible static site without framework or CDN (only for a project with no framework) | frontend-engineer |
| `nextjs-typescript` | Next.js in strict TypeScript with Tailwind: server components first, no secret in `NEXT_PUBLIC_`, type check, lint, tests and build | frontend-engineer |
| `flutter-mobile` | Flutter for Android and iOS: secure storage, declared permissions, configuration through `--dart-define`, `flutter analyze` and `flutter test` | mobile-engineer |
| `fastapi-backend` | FastAPI, Pydantic, SQLAlchemy 2.0, reversible Alembic migrations, PostgreSQL as the truth, Redis with TTLs, tests on a disposable database | backend-engineer, database-engineer |
| `media-provenance` | SHA-256, hybrid Ed25519 + ML-DSA signatures, RFC 3161 and C2PA with recognised libraries only: original kept byte for byte, canonical signed data, keys outside the repository, tests that tamper with the file | backend-engineer, cryptography-engineer, security-auditor |
| `docker-deploy` | Dockerfiles, Compose, Nginx, GitHub Actions, S3-compatible storage (R2), OpenTelemetry, Prometheus and Grafana; never deploys | devops-engineer, reliability-engineer |
| `post-quantum-crypto` | Prefer the NIST post-quantum standards (ML-KEM, ML-DSA, SLH-DSA) in hybrid with a classical algorithm, crypto agility, honest limits where a standard is still classical | backend-engineer, cryptography-engineer, devops-engineer, mobile-engineer, network-engineer, security-auditor, software-architect |
| `seo` | Technical SEO: metadata, canonical and `hreflang`, server-rendered content, `robots.txt` and sitemap, `noindex` on private pages, JSON-LD that matches the page, no invented claims | frontend-engineer, seo-specialist |
| `aeo` | Answer Engine Optimization: one real question per heading, a direct answer first, steps and tables, FAQ or HowTo data only when visible | documentation-agent, seo-specialist |
| `geo` | Generative Engine Optimization: a clear entity, self-contained passages, precise sourced facts, AI crawler access left to the project's decision, nothing hidden aimed at AI | documentation-agent, seo-specialist |
| `saas-security` | Passkeys, MFA, Argon2id, sessions, deny by default, tenant isolation, rate limits, replay protection, hashed API keys, audit log | backend-engineer, security-auditor |
| `gdpr-privacy` | Minimisation, location hidden by default, recorded consent, export and deletion, retention jobs, impact assessment; never claims compliance | backend-engineer, compliance-reviewer, database-engineer |
| `public-api` | OpenAPI contract, `/v1` versioning, scopes and quotas, `Idempotency-Key`, problem details, resumable uploads, signed webhooks | backend-engineer, software-architect |
| `billing-subscriptions` | Plans and prices as data, payment provider in test mode only, signed webhooks, atomic quotas, immutable invoices | backend-engineer |
| `media-forensics` | Pluggable detectors, every analysis recorded, measured on separate data, probabilities per detector, never "real because nothing was found" | ai-engineer |

Every role receives its skills on every project. That is why each technology skill starts with the condition under which it applies ("Applies when the project's package.json depends on `next`"): on a project without that technology, the agent ignores it.

**Adding a skill.**
1. Create `skills/<name>/SKILL.md`.
2. Add `- <name>` to the `skills:` list of the roles that should use it.
3. Restart `sads run`.

A skill name with no matching `SKILL.md` is ignored when the prompt is built. The test suite checks that every shipped role only lists existing skills.

**Skill or project instructions?**
- A **skill** is know-how valid for any project: how to build a static site.
- **Project instructions** are facts about one project: "the site is for a photography studio in Lyon, in French".
- The **knowledge base** holds what was learned on a project: lessons captured after a failure, and `.sads/knowledge/*.md` files ([User guide](user-guide.md#6-knowledge)).

## What an agent receives

Each agent session gets two texts. SADS builds them itself; the model sees nothing else of SADS.

### The system prompt (`build_system_prompt`)

In this order:

1. The role's Markdown body, including "Rules that always apply".
2. `## Skill: <name>`, then the skill's text, for each skill of the role.
3. `## Project instructions (<project>)`, from `instructions:` in `.sads/project.yaml`.
4. `## Your write scope`: the effective scope, meaning the project's `write_scopes` for this role if set, else the role's own `write_scope`. Only for roles that write.
5. `## Quality gates SADS will run after you finish`: each gate's name and command.

### The task prompt (`build_task_prompt`)

In this order:

1. `# Task: <title>`, then the task's specification, written by the planner (or by you, in a hand-written plan).
2. `## Acceptance criteria`: the task's criteria.
3. `## Previous attempt failed`: only on a retry. It holds the failure evidence (gate output, review findings, scope violation), followed by "Fix the cause before anything else."
4. `## Merge conflicts to resolve first`: only when integration found conflicts.
5. `## Output of prerequisite task: <title>`: the summary of each task this one depends on.
6. `## Relevant knowledge`: up to three entries from this project's knowledge and the shared global knowledge, never another project's.

Two roles get a different task prompt:
- **The planner** receives the mission goal, the project's gates, the catalogue of dispatchable roles with their descriptions, and the JSON schema its plan must follow.
- **The reviewer** receives the task, the commit range to review (`git diff base..head`), the gate results on that exact commit, and the JSON format of its verdict.

### A real example

This is what the first task of the static site tutorial receives: a `frontend-engineer` task on the project `mon-site`. The texts are abridged here.

```text
=== SYSTEM PROMPT ===
# Frontend Engineer
Follow the project's component and styling conventions. Keep components accessible ...

## Rules that always apply
- Work only inside the task workspace. ...

## Skill: testing
...
## Skill: debugging
...
## Skill: static-website
Applies only when the project is a plain static website with no framework ...
- Plain HTML5, CSS and, only where it adds something, small vanilla JavaScript. ...
## Skill: nextjs-typescript
Applies when the project's package.json depends on `next`. Otherwise ignore this skill.
...

## Project instructions (mon-site)
Site vitrine en français pour « Atelier Lumière », un studio de photographie à Lyon.
...
Toute page doit passer : python tools/check_site.py site

## Your write scope
You may only modify paths matching: site/**

## Quality gates SADS will run after you finish
- site-check: `python tools/check_site.py site`

=== TASK PROMPT ===
# Task: Feuille de style partagée, menu responsive, pied de page et page d'accueil

Dans site/, créer site/css/style.css (variables CSS, typographie, mise en page, ...

## Acceptance criteria
- site/css/style.css existe et est référencé par index.html via un chemin relatif
- Le menu se replie/adapte sous ~700px (media query) et reste utilisable au clavier
...
```

Reading this prompt before approving the plan is useful. In this tutorial it exposed a contradiction:
- the task had to link to pages that did not exist yet;
- the project's gate rejects broken links.

One line added to the project instructions fixed it before any money was spent ("create a minimal placeholder page for any page you link to that does not exist yet").

### Seeing the prompts of a run

Every run's conversation is stored in `<SADS_HOME>/transcripts/<run>.jsonl`. You can read it on the Run page of the dashboard, or through `GET /api/v1/runs/<id>/transcript`. To compute the prompts of a task without running it:

```python
# uv run python, from the SADS checkout
from sads.core.settings import Settings
from sads.db.session import create_db_engine, create_session_factory
from sads.db.models import Task, Project
from sads.agents.roles import get_role
from sads.projects.registry import project_config
from sads.orchestrator.dispatch import build_system_prompt, build_task_prompt
from sads.knowledge.store import knowledge_for_prompt

engine = create_db_engine(Settings().effective_database_url)
with create_session_factory(engine)() as db:
    task = db.get_one(Task, "<task id>")
    project = db.get_one(Project, task.project_id)
    print(build_system_prompt(get_role(task.role), project_config(project)))
    print(build_task_prompt(task, [], None, knowledge_for_prompt(db, task)))
```

The real prompt of a run also contains the outputs of prerequisite tasks and the previous failure, which only exist once the task actually runs.

## Customising, in practice

| Goal | Where |
|---|---|
| Tell every agent of one project something (language, audience, conventions) | `instructions:` in `.sads/project.yaml` |
| Restrict where a role may write in one project | `write_scopes:` in `.sads/project.yaml` |
| Change what decides that work is acceptable | `gates:` in `.sads/project.yaml` |
| Teach a technique to a role, for every project | A skill, listed in the role's `skills:` |
| Change a role's behaviour or tools everywhere | Its file in `agents/` |
| Choose which model plays which role | `routing.role_overrides` in `providers.yaml` ([Configuring providers](providers.md)) |
| Choose which roles a mission uses | Read the proposed plan before approving it. To use another plan, cancel the mission (`sads mission cancel <id>`), create a new one and attach your own plan before planning it automatically: `sads mission plan <id> plan.yaml` |

Edits to `agents/` and `skills/` change your SADS checkout. Keep them in a branch or a fork, so that `git pull` to upgrade SADS does not conflict with them.
