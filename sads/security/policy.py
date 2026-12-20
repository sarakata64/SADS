"""Policy engine: decides whether an agent may perform a tool call.

The same engine serves every runtime:
* Claude Code, through the PreToolUse hook (``sads.security.hook``);
* the built-in ``sads_agent`` loop, which calls ``evaluate`` before executing a tool;
* external CLIs, through ``check_changed_paths`` after the run (reduced control).

Principles:
* **Default deny.** Unknown tools are refused.
* **Confinement.** All paths must resolve inside the task workspace or a declared
  scratch directory.
* **Write scope.** Writes must match the role's globs. SADS control files
  (``.sads/``, ``.claude/``, ``.git/``) are never writable by agents.
* **Shell rules.** Destructive, publishing, privilege, remote-git and (by default)
  network commands are refused. Any absolute path outside the workspace is refused.
* The model is not trusted: repository content may contain prompt injections.
"""

from __future__ import annotations

import fnmatch
import json
import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import BaseModel, Field


class Verdict(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str
    category: str
    target: str = ""
    needs_approval: bool = False  # a human could authorise this (destructive op)

    @property
    def allowed(self) -> bool:
        return self.verdict is Verdict.ALLOW


class RunPolicy(BaseModel):
    """Everything the policy needs, serialisable for the out-of-process hook."""

    run_id: str
    project_id: str
    role: str
    workspace: str
    write_globs: list[str] = Field(default_factory=lambda: ["**"])
    tools: list[str] = Field(default_factory=list)  # logical tool categories allowed
    allow_web: bool = False
    protected_branches: list[str] = Field(default_factory=lambda: ["main", "master"])
    extra_dirs: list[str] = Field(default_factory=list)  # e.g. the CLI's own scratch dir
    audit_log: str | None = None
    max_command_chars: int = 8000
    # Exact commands a human approved for this task. They lift only the refusals marked
    # ``needs_approval``; every other rule still applies to them.
    approved_commands: list[str] = Field(default_factory=list)

    def save(self, path: Path) -> None:
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> RunPolicy:
        return cls.model_validate_json(path.read_text(encoding="utf-8"))


# Logical categories. Roles grant categories, runtimes map their tool names onto them.
READ, WRITE, SHELL, WEB, META = "read", "write", "shell", "web", "meta"

CLAUDE_TOOLS: dict[str, str] = {
    "Read": READ,
    "Glob": READ,
    "Grep": READ,
    "LS": READ,
    "NotebookRead": READ,
    "Write": WRITE,
    "Edit": WRITE,
    "MultiEdit": WRITE,
    "NotebookEdit": WRITE,
    "Bash": SHELL,
    "PowerShell": SHELL,
    "BashOutput": SHELL,
    "KillShell": SHELL,
    "KillBash": SHELL,
    "WebFetch": WEB,
    "WebSearch": WEB,
    "TodoWrite": META,
    # Returns the final answer when SADS asks for --json-schema; no side effect.
    "StructuredOutput": META,
    "Task": META,
    "Agent": META,
}

SADS_TOOLS: dict[str, str] = {
    "read_file": READ,
    "list_dir": READ,
    "search": READ,
    "write_file": WRITE,
    "edit_file": WRITE,
    "run_command": SHELL,
    "finish": META,
}

ALWAYS_PROTECTED = (".git", ".sads", ".claude")
SECRET_PATTERNS = (
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    ".npmrc",
    ".pypirc",
    ".netrc",
    "credentials*.json",
    "*.keystore",
    "*.jks",
)
SECRET_EXCEPTIONS = (".env.example", ".env.sample", ".env.template")

_DENY_COMMANDS: list[tuple[str, str, bool]] = [
    # (regex, reason, needs_approval)
    (r"\bgit\s+push\b", "pushing is reserved to SADS after approval", False),
    (r"\bgit\s+remote\b", "changing git remotes is not allowed", False),
    (r"\bgit\s+config\b.*--(global|system)\b", "global git configuration is off-limits", False),
    (r"\bgit\s+reset\b.*--hard\b", "hard reset is destructive", True),
    (
        r"\bgit\s+(tag|filter-branch|filter-repo|update-ref|worktree|replace)\b",
        "history/ref administration is reserved to SADS",
        False,
    ),
    (
        r"\bgit\s+branch\s+(-\w*[dDmM]\w*|--delete|--move)\b",
        "deleting or renaming branches is reserved to SADS",
        False,
    ),
    (r"\bgit\s+(clone|fetch|pull)\b", "network git operations are reserved to SADS", False),
    (r"\b(sudo|su|runas|doas)\b", "privilege escalation is not allowed", False),
    (
        r"\b(shutdown|reboot|halt|poweroff|diskpart|mkfs\w*|format\.com)\b",
        "system administration is not allowed",
        False,
    ),
    (r"\bformat\s+[a-z]:", "formatting disks is not allowed", False),
    (r"\breg(\.exe)?\s+(add|delete|import)\b", "registry changes are not allowed", False),
    (r"\bset-executionpolicy\b", "execution policy changes are not allowed", False),
    (r"\b(invoke-expression|iex)\b", "dynamic code execution is not allowed", False),
    (r"\|\s*(ba|z|da)?sh\b", "piping into a shell is not allowed", False),
    (r"\bdd\s+if=", "raw disk writes are not allowed", False),
    (r"\bchmod\s+(-R\s+)?[0-7]*777\b", "world-writable permissions are not allowed", False),
    (
        r"\b(npm|pnpm|yarn)\s+publish\b|\btwine\s+upload\b|\bcargo\s+publish\b|\bdocker\s+push\b|\bgh\s+(release|pr\s+merge|repo)\b|\bgem\s+push\b",
        "publishing is reserved to the release process",
        False,
    ),
    (r"\bdocker\s+run\b.*--privileged", "privileged containers are not allowed", False),
    (
        r"\brm\s+(-\w*\s+)*(/|~|\$HOME|\*)(\s|$)",
        "recursive deletion of a root or home directory",
        False,
    ),
    (
        r"(^|[\s\"'=/\\])\.(git|sads|claude)([/\\]|[\s\"']|$)",
        "'.git', '.sads' and '.claude' are controlled by SADS, not by agents",
        False,
    ),
    (
        r"(%userprofile%|\$env:userprofile|\$home\b|~[/\\])",
        "the home directory is outside the workspace",
        False,
    ),
]
_NETWORK_COMMANDS = (
    r"\b(curl|wget|invoke-webrequest|iwr|invoke-restmethod|irm|ssh|scp|sftp|rsync"
    r"|nc|ncat|netcat|telnet|ftp)\b"
)


class PolicyEngine:
    def __init__(self, policy: RunPolicy) -> None:
        self.policy = policy
        self.workspace = Path(policy.workspace).resolve()
        self.extra_dirs = [Path(d).resolve() for d in policy.extra_dirs]

    # --- entry points ---------------------------------------------------------------

    def evaluate_claude(
        self, tool_name: str, tool_input: dict[str, Any], *, cwd: str | None = None
    ) -> Decision:
        if tool_name.startswith("mcp__"):
            return self._deny("mcp", "MCP tools are not enabled for SADS agents", tool_name)
        category = CLAUDE_TOOLS.get(tool_name)
        if category is None:
            return self._deny(
                "unknown", f"tool '{tool_name}' is not on the SADS allow-list", tool_name
            )
        base = Path(cwd).resolve() if cwd else self.workspace
        if category == READ:
            path = (
                tool_input.get("file_path")
                or tool_input.get("path")
                or tool_input.get("notebook_path")
            )
            return self.check_read(str(path) if path else ".", base=base)
        if category == WRITE:
            path = tool_input.get("file_path") or tool_input.get("notebook_path")
            if not path:
                return self._deny(WRITE, "write without a target path", tool_name)
            return self.check_write(str(path), base=base)
        if category == SHELL:
            if tool_name in ("BashOutput", "KillShell", "KillBash"):
                return self._allow_category(SHELL, tool_name)
            return self.check_command(str(tool_input.get("command", "")))
        if category == WEB:
            return self._check_web(str(tool_input.get("url") or tool_input.get("query") or ""))
        return self._allow_category(META, tool_name)

    def evaluate_sads(self, tool_name: str, args: dict[str, Any]) -> Decision:
        category = SADS_TOOLS.get(tool_name)
        if category is None:
            return self._deny(
                "unknown", f"tool '{tool_name}' is not on the SADS allow-list", tool_name
            )
        if category == READ:
            return self.check_read(str(args.get("path", ".")))
        if category == WRITE:
            return self.check_write(str(args.get("path", "")))
        if category == SHELL:
            argv = args.get("argv")
            if isinstance(argv, list):
                command = " ".join(shlex.quote(str(a)) for a in argv)
            else:
                command = str(args.get("command", ""))
            return self.check_command(command)
        return self._allow_category(META, tool_name)

    # --- checks ---------------------------------------------------------------------

    def check_read(self, raw: str, *, base: Path | None = None) -> Decision:
        if not self._granted(READ):
            return self._deny(READ, f"role '{self.policy.role}' may not read files", raw)
        path = self._resolve(raw, base)
        if path is None or not self._inside_allowed(path):
            return self._deny(READ, "path is outside the task workspace", raw)
        if self._is_secret(path):
            return self._deny(READ, "secret files are never readable by agents", raw, approval=True)
        return Decision(Verdict.ALLOW, "read inside workspace", READ, raw)

    def check_write(self, raw: str, *, base: Path | None = None) -> Decision:
        if not self._granted(WRITE):
            return self._deny(WRITE, f"role '{self.policy.role}' may not modify files", raw)
        path = self._resolve(raw, base)
        if path is None:
            return self._deny(WRITE, "invalid path", raw)
        if any(path.is_relative_to(d) for d in self.extra_dirs):
            return Decision(Verdict.ALLOW, "write to scratch directory", WRITE, raw)
        if not path.is_relative_to(self.workspace):
            return self._deny(WRITE, "path is outside the task workspace", raw)
        rel = PurePosixPath(path.relative_to(self.workspace).as_posix())
        if rel.parts and rel.parts[0] in ALWAYS_PROTECTED:
            return self._deny(WRITE, f"'{rel.parts[0]}/' is controlled by SADS, not by agents", raw)
        if self._is_secret(path):
            return self._deny(WRITE, "secret files are never writable by agents", raw)
        if not matches_any(str(rel), self.policy.write_globs):
            return self._deny(
                WRITE, f"'{rel}' is outside the write scope of role '{self.policy.role}'", raw
            )
        return Decision(Verdict.ALLOW, "write inside role scope", WRITE, raw)

    def check_command(self, command: str) -> Decision:
        if not self._granted(SHELL):
            return self._deny(SHELL, f"role '{self.policy.role}' may not run commands", command)
        if not command.strip():
            return self._deny(SHELL, "empty command", command)
        if len(command) > self.policy.max_command_chars:
            return self._deny(SHELL, "command too long to audit", command[:200])
        lowered = command.lower()
        approved = command.strip() in {c.strip() for c in self.policy.approved_commands}
        for pattern, reason, approval in _DENY_COMMANDS:
            if re.search(pattern, lowered) and not (approval and approved):
                return self._deny(SHELL, reason, command, approval=approval)
        if not self.policy.allow_web and re.search(_NETWORK_COMMANDS, lowered):
            return self._deny(SHELL, "network commands are not allowed for this role", command)
        for branch in self.policy.protected_branches:
            if not approved and re.search(
                rf"\bgit\s+(checkout|switch|merge|rebase)\b[^\n;&|]*\b{re.escape(branch.lower())}\b",
                lowered,
            ):
                return self._deny(
                    SHELL, f"'{branch}' is a protected branch", command, approval=True
                )
        secrets = [] if approved else _secret_tokens(command)
        if secrets:
            return self._deny(
                SHELL, f"commands may not touch secret files: {secrets[:3]}", command, approval=True
            )
        outside = self._absolute_paths_outside(command)
        if outside:
            return self._deny(
                SHELL, f"command references paths outside the workspace: {outside[:3]}", command
            )
        return Decision(Verdict.ALLOW, "command allowed", SHELL, command)

    def check_changed_paths(self, changed: Iterable[str]) -> list[Decision]:
        """Post-run check for runtimes without pre-execution hooks. Returns denials."""
        return [
            d for d in (self.check_write(str(self.workspace / p)) for p in changed) if not d.allowed
        ]

    # --- helpers --------------------------------------------------------------------

    def _check_web(self, target: str) -> Decision:
        if self.policy.allow_web and self._granted(WEB):
            return Decision(Verdict.ALLOW, "web access granted to role", WEB, target)
        return self._deny(WEB, f"role '{self.policy.role}' has no web access", target)

    def _granted(self, category: str) -> bool:
        return category in self.policy.tools

    def _allow_category(self, category: str, target: str) -> Decision:
        return Decision(Verdict.ALLOW, "tool allowed", category, target)

    def _deny(self, category: str, reason: str, target: str, *, approval: bool = False) -> Decision:
        return Decision(Verdict.DENY, reason, category, target[:500], needs_approval=approval)

    def _resolve(self, raw: str, base: Path | None) -> Path | None:
        if "\x00" in raw:
            return None
        try:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = (base or self.workspace) / candidate
            return candidate.resolve()
        except (OSError, RuntimeError, ValueError):
            return None

    def _inside_allowed(self, path: Path) -> bool:
        return path.is_relative_to(self.workspace) or any(
            path.is_relative_to(d) for d in self.extra_dirs
        )

    def _is_secret(self, path: Path) -> bool:
        return is_secret_name(path.name)

    def _absolute_paths_outside(self, command: str) -> list[str]:
        found: list[str] = []
        # The program itself may live anywhere (interpreters, compilers); its arguments
        # may not point outside the workspace.
        arguments = re.sub(r"(^|&&|\|\||[;|&\n])\s*(\"[^\"]*\"|'[^']*'|\S+)", r"\1 ", command)
        for match in re.finditer(
            r"(?<![\w.-])([A-Za-z]:[\\/][^\s\"'|;&<>]*|/(?:[\w.-]+/)+[\w.-]*)", arguments
        ):
            token = match.group(1).rstrip(",)")
            if re.fullmatch(r"/[A-Za-z?]{1,3}", token):  # Windows switches such as /s or /q
                continue
            if token.startswith("/dev/null"):
                continue
            resolved = self._resolve(token, None)
            if resolved is None or not self._inside_allowed(resolved):
                found.append(token)
        return found


def is_secret_name(name: str) -> bool:
    lowered = name.lower()
    if lowered in SECRET_EXCEPTIONS:
        return False
    return any(fnmatch.fnmatch(lowered, pattern) for pattern in SECRET_PATTERNS)


def _secret_tokens(command: str) -> list[str]:
    found = []
    for token in re.split(r"[\s\"'=;|&<>()]+", command):
        name = re.split(r"[/\\]", token)[-1]
        if name and is_secret_name(name):
            found.append(token)
    return found


def matches_any(rel_path: str, globs: Iterable[str]) -> bool:
    """Glob match where ``**`` spans directories and ``*`` stays within one segment."""
    return any(_glob_regex(g).fullmatch(rel_path) for g in globs)


def _glob_regex(glob: str) -> re.Pattern[str]:
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out += r"(?:.*/)?"
            i += 3
        elif glob.startswith("**", i):
            out += r".*"
            i += 2
        elif glob[i] == "*":
            out += r"[^/]*"
            i += 1
        elif glob[i] == "?":
            out += r"[^/]"
            i += 1
        else:
            out += re.escape(glob[i])
            i += 1
    return re.compile(out)


def decision_record(policy: RunPolicy, tool: str, decision: Decision) -> str:
    return json.dumps(
        {
            "run_id": policy.run_id,
            "project_id": policy.project_id,
            "tool": tool,
            "category": decision.category,
            "target": decision.target,
            "decision": decision.verdict.value,
            "reason": decision.reason,
            "needs_approval": decision.needs_approval,
        },
        ensure_ascii=False,
    )
