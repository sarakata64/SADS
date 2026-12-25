# SADS security

SADS lets AI agents change code on your machine. This document describes:
- what protects you;
- what SADS does not protect against;
- how to run it safely.

The design is in [ARCHITECTURE.md §11](architecture/ARCHITECTURE.md#11-security). This document is the operator's view.

## Threat model

| Threat | Example |
|---|---|
| A model that misbehaves | It follows a prompt injection hidden in the repository, an issue text or a web page, or it simply makes a destructive mistake |
| A compromised or careless provider | It sees the prompts and code you send it |
| Another local user, or a web page in your browser | It tries to reach the SADS API |
| Tampering with history | Someone edits the database to hide what an agent or a human did |

SADS assumes the person who installs it controls the machine and the SADS account. It is a single-user tool.

## What protects you

### Agents act only through a policy SADS enforces

- **The policy is enforced outside the model.**
  - Claude Code runs with a PreToolUse hook (`python -m sads.security.hook`) that checks every tool call. It is never started with `bypassPermissions`.
  - With the built-in `sads_agent` runtime, the model never touches the machine: SADS executes each tool call itself, after the same policy check.
- **Unknown tools are denied.** Each role has a tool list (read, write, shell, web) and a write scope (globs).
- **Paths are confined.** Writes outside the task's worktree or outside the role's scope are refused. So is any access to `.git/`, `.sads/`, `.claude/` or secret files (`.env`, keys, keystores, credentials files).
- **Shell commands are filtered.** These are refused:
  - pushes and publishing;
  - git configuration changes and ref or branch administration;
  - hard resets;
  - privilege escalation and piping into a shell;
  - network tools (unless the role has web access);
  - arguments pointing outside the worktree.
- **Some destructive commands can be approved.** A hard reset or a checkout of a protected branch becomes an approval request for that exact command; nothing else is lifted. Pushing, publishing and ref administration are never approvable for an agent.
- **Changes are checked after every run.** SADS checks every changed path against the role's scope. A run that went out of scope is quarantined under `refs/sads/rejected/<run>`, and its work is not used.
- **External agent CLIs have reduced control.** They cannot be policed tool by tool, so they are marked `reduced_control`, and the post-run scope check is their main guard.

### Nothing reaches your branches without evidence and a human

- **Each task works in its own worktree and branch.** Tasks never write to your checkout.
- **A task is done only with evidence:**
  - the project's gates pass on its exact commit (logs are stored with their SHA-256);
  - the built-in secret scanner finds nothing;
  - an independent reviewer, on another model when available, approves.
- **Delivery is guarded.**
  - The gates are re-run on the mission's integration commit.
  - A human must approve that exact commit.
  - SADS refuses to deliver if the branch or `main` has moved.
- **SADS never pushes.**

### Secrets

- **No secret is stored in configuration.** `providers.yaml` holds references: `env://VAR` reads an environment variable; `secret://name` reads the OS keychain (`sads secret set name`). A literal key is rejected when the file is loaded.
- **Keys and webhook addresses typed in the dashboard go straight to the OS keychain** (`secret://provider-<id>`, `secret://webhook-<name>`), after the rest of the change has been checked. The API never returns them, the pages clear them once saved, and SADS deletes the entries it created when they are no longer used.
- **Webhook messages carry no secrets and no code**: a title, one sentence, a project name and a link. Webhook failures are recorded without the address.
- **Monitoring tools read the token from a file.** Prometheus and the Alertmanager of `docker/observability` use `credentials_file`, so the token is never written in their configuration; their ports are published on 127.0.0.1 only.
- **Gates receive secrets only on request.** A gate gets a secret only if it declares it in `env`, and its value is masked in the gate log.
- **Secrets are never put in agent prompts.** The secret scanner blocks a change that contains one.
- **The API token is a 256-bit random value.**
  - It is stored in `SADS_HOME/config/api_token`: mode 0600 on POSIX; on Windows, protected by your profile's ACL in `%LOCALAPPDATA%`.
  - It is never included in backups.

### The API

- **Loopback by default.** It listens on `127.0.0.1`; binding elsewhere requires `--allow-remote`.
- **Every `/api/v1` endpoint requires the bearer token,** compared in constant time. The WebSocket receives it in its first message, never in the URL.
- **Sign-in links carry a one-time code, not the token.** `sads up` and `sads open` create a random 256-bit code, valid 60 seconds and usable once, and open `/#/login/<code>`. The code is in the URL fragment, which browsers never send to a server, so it appears in no access log. The dashboard trades it once (`POST /api/v1/auth/exchange`) for the token, then removes it from the address bar and the history. Only the code's SHA-256 is written to disk (`SADS_HOME/login-codes`, never backed up). Anyone who can run `sads open` as you can already read the token file.
- **Browser protections.** No CORS: the dashboard is served from the API's own origin under a strict Content-Security-Policy (`default-src 'self'`, no inline script, `frame-ancestors 'none'`), with `nosniff` and `no-referrer`. A web page in your browser can neither read the API nor frame the dashboard.
- **File access is confined.** The API serves transcripts and gate logs only from inside `SADS_HOME`.

### Accountability

- **Every security decision is recorded.** Policy refusals, approvals and their deciders, deliveries and the hook's decisions are written to an append-only, hash-chained audit log.
- **Tampering is detected.** `sads audit verify` (or the Security page) detects any altered, removed or reordered record, and names the first broken one.

### Data and providers

- **Classification restricts providers.**
  - Confidential projects are routed only to `self_hosted` or `local` providers.
  - `local-only` projects are routed only to `local` providers.
  - `allowed_providers` restricts a project further.
- **Projects are kept apart.** Knowledge and prompts never mix them: a project's agents see only that project's knowledge and the shared global entries.

## What SADS does not protect against

- **Gates run agent-written code.** Tests and builds execute the code the agent wrote. A host gate runs it with your user's privileges. Run gates in Docker (`docker_image` in `project.yaml`), without network (the default for Docker gates), when the code or the model is not trusted.
- **Allowed commands also run agent-written code.** A role with shell access runs commands in its worktree, with your privileges (`python -m pytest`, `npm test`). The policy blocks known dangerous patterns, but it is a filter, not a sandbox. For untrusted work, run the whole of SADS in its Docker image, or in a VM.
- **Claude Code enforcement depends on Claude Code.** It relies on Claude Code honouring its PreToolUse hook; SADS tests this live (`tests/live`). The post-run scope check and the gates remain as a second line.
- **Your provider sees what you send it.** Choose providers per project classification.
- **SADS does not protect the machine itself.** Anyone with your user account can read `SADS_HOME`, including the API token and transcripts.
- **There is no multi-user access control.** One token gives full control.

## Running SADS safely

1. Keep the API on loopback. If you need remote access, use an SSH tunnel or a TLS reverse proxy with its own authentication. Never expose the port directly.
2. Give each project a `classification` and, for sensitive code, `allowed_providers`.
3. Run gates in Docker for any project whose code or model output you do not fully trust.
4. Keep write scopes narrow for roles that should not touch everything (`write_scopes` in `project.yaml`).
5. Store provider keys with `sads secret set`, or in environment variables, and never in files in a repository.
6. Read approval requests before deciding: the Approvals page shows the exact command or diff.
7. Run `sads audit verify` regularly, and keep backups (`sads backup create`). They contain transcripts and code excerpts: store them like source code.
8. Rotate the API token if it may have leaked: stop `sads serve`, delete `SADS_HOME/config/api_token`, run `sads token show` (a new one is created), then sign in to the dashboard again.

## Reporting a vulnerability

Please report security issues privately through GitHub's "Report a vulnerability" (Security tab of the repository), not in public issues.
