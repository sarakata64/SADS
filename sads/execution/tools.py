"""Workspace tools for the built-in ``sads_agent`` runtime.

Each tool is executed only after ``PolicyEngine.evaluate_sads`` allowed it. The tools
still re-check confinement and cap their output: defence in depth.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from sads.execution.process import build_env, run_process
from sads.providers.types import ToolSpec
from sads.security.policy import is_secret_name

MAX_READ_CHARS = 100_000
MAX_OUTPUT_CHARS = 20_000
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target"}

TOOL_SPECS: dict[str, ToolSpec] = {
    "read_file": ToolSpec(
        "read_file",
        "Read a text file from the workspace. Optional 1-based line offset and line limit.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path relative to the workspace root"},
                "offset": {"type": "integer"},
                "limit": {"type": "integer"},
            },
            "required": ["path"],
        },
    ),
    "list_dir": ToolSpec(
        "list_dir",
        "List the entries of a workspace directory.",
        {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    ),
    "search": ToolSpec(
        "search",
        "Search workspace files with a regular expression. Returns path:line: text matches.",
        {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {"type": "string", "description": "Directory to search, default '.'"},
                "glob": {"type": "string", "description": "Optional filename filter such as *.py"},
            },
            "required": ["pattern"],
        },
    ),
    "write_file": ToolSpec(
        "write_file",
        "Create or overwrite a text file in the workspace.",
        {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    ),
    "edit_file": ToolSpec(
        "edit_file",
        "Replace one exact, unique occurrence of old_text with new_text in a workspace file.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
            },
            "required": ["path", "old_text", "new_text"],
        },
    ),
    "run_command": ToolSpec(
        "run_command",
        "Run a program in the workspace (no shell). Give the program and its arguments as a list.",
        {
            "type": "object",
            "properties": {
                "argv": {"type": "array", "items": {"type": "string"}},
                "timeout_s": {"type": "integer"},
            },
            "required": ["argv"],
        },
    ),
    "finish": ToolSpec(
        "finish",
        "Call when the task is complete. Summarise what changed and how it was verified.",
        {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]},
    ),
}

CATEGORY_OF = {
    "read_file": "read",
    "list_dir": "read",
    "search": "read",
    "write_file": "write",
    "edit_file": "write",
    "run_command": "shell",
    "finish": "meta",
}


class ToolError(Exception):
    pass


class WorkspaceTools:
    def __init__(self, workspace: Path, *, inherit_env: list[str] | None = None) -> None:
        self.root = workspace.resolve()
        self.inherit_env = inherit_env or []

    def specs_for(self, categories: list[str]) -> list[ToolSpec]:
        allowed = set(categories) | {"meta"}
        return [spec for name, spec in TOOL_SPECS.items() if CATEGORY_OF[name] in allowed]

    async def execute(self, name: str, args: dict[str, Any]) -> str:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            raise ToolError(f"unknown tool {name}")
        result: str = await handler(**args)
        return result[:MAX_OUTPUT_CHARS] + (
            "\n[output truncated]" if len(result) > MAX_OUTPUT_CHARS else ""
        )

    def _path(self, raw: str) -> Path:
        path = (self.root / raw).resolve()
        if not path.is_relative_to(self.root):
            raise ToolError("path escapes the workspace")
        return path

    async def _tool_read_file(self, path: str, offset: int = 1, limit: int = 2000) -> str:
        target = self._path(path)
        if not target.is_file():
            raise ToolError(f"{path} is not a file")
        text = target.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        start = max(offset, 1) - 1
        chunk = lines[start : start + max(1, min(limit, 5000))]
        body = "\n".join(f"{start + i + 1}\t{line}" for i, line in enumerate(chunk))
        return body[:MAX_READ_CHARS] or "(empty file)"

    async def _tool_list_dir(self, path: str = ".") -> str:
        target = self._path(path)
        if not target.is_dir():
            raise ToolError(f"{path} is not a directory")
        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        return (
            "\n".join(f"{e.name}/" if e.is_dir() else e.name for e in entries[:1000]) or "(empty)"
        )

    async def _tool_search(self, pattern: str, path: str = ".", glob: str | None = None) -> str:
        regex = re.compile(pattern)
        base = self._path(path)
        hits: list[str] = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                if glob and not Path(name).match(glob):
                    continue
                if is_secret_name(name):  # never surface secret files' content
                    continue
                file = Path(dirpath) / name
                try:
                    if file.stat().st_size > 2_000_000:
                        continue
                    text = file.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    if regex.search(line):
                        hits.append(
                            f"{file.relative_to(self.root).as_posix()}:{number}: {line[:300]}"
                        )
                        if len(hits) >= 200:
                            return "\n".join(hits) + "\n[more matches omitted]"
        return "\n".join(hits) or "(no matches)"

    async def _tool_write_file(self, path: str, content: str) -> str:
        target = self._path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"wrote {len(content)} characters to {path}"

    async def _tool_edit_file(self, path: str, old_text: str, new_text: str) -> str:
        target = self._path(path)
        text = target.read_text(encoding="utf-8")
        count = text.count(old_text)
        if count != 1:
            raise ToolError(f"old_text occurs {count} times in {path}; it must occur exactly once")
        target.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
        return f"edited {path}"

    async def _tool_run_command(self, argv: list[str], timeout_s: int = 300) -> str:
        if not argv:
            raise ToolError("argv is empty")
        result = await run_process(
            [str(a) for a in argv],
            cwd=self.root,
            env=build_env(inherit=self.inherit_env),
            timeout_s=max(1, min(timeout_s, 1800)),
            idle_timeout_s=600,
        )
        status = (
            "timed out"
            if result.timed_out or result.idle_timed_out
            else f"exit code {result.returncode}"
        )
        out, err = result.stdout[-12000:], result.stderr[-6000:]
        return f"{status}\n--- stdout ---\n{out}\n--- stderr ---\n{err}"

    async def _tool_finish(self, summary: str) -> str:
        return summary
