from __future__ import annotations

import sys
from pathlib import Path

import pytest

from sads.execution.tools import ToolError, WorkspaceTools


@pytest.fixture
def ws(tmp_path: Path) -> WorkspaceTools:
    root = tmp_path / "ws"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (root / ".env").write_text("API_TOKEN=abc\n", encoding="utf-8")
    return WorkspaceTools(root)


async def test_read_list_search(ws: WorkspaceTools) -> None:
    assert "1\tdef f():" in await ws.execute("read_file", {"path": "src/app.py"})
    assert "2\t    return 1" in await ws.execute(
        "read_file", {"path": "src/app.py", "offset": 2, "limit": 1}
    )
    assert (await ws.execute("list_dir", {"path": "."})).splitlines() == ["src/", ".env"]
    hits = await ws.execute("search", {"pattern": "return"})
    assert hits == "src/app.py:2:     return 1"


async def test_search_never_returns_secret_files(ws: WorkspaceTools) -> None:
    assert await ws.execute("search", {"pattern": "API_TOKEN"}) == "(no matches)"


async def test_write_and_edit(ws: WorkspaceTools) -> None:
    await ws.execute("write_file", {"path": "new/dir/x.txt", "content": "a b a"})
    assert (ws.root / "new" / "dir" / "x.txt").read_text(encoding="utf-8") == "a b a"
    with pytest.raises(ToolError, match="2 times"):
        await ws.execute("edit_file", {"path": "new/dir/x.txt", "old_text": "a", "new_text": "c"})
    await ws.execute("edit_file", {"path": "new/dir/x.txt", "old_text": "b", "new_text": "c"})
    assert (ws.root / "new" / "dir" / "x.txt").read_text(encoding="utf-8") == "a c a"


async def test_paths_cannot_escape(ws: WorkspaceTools) -> None:
    with pytest.raises(ToolError, match="escapes"):
        await ws.execute("read_file", {"path": "../outside.txt"})
    with pytest.raises(ToolError, match="unknown tool"):
        await ws.execute("format_disk", {})


async def test_run_command_without_shell(ws: WorkspaceTools) -> None:
    out = await ws.execute("run_command", {"argv": [sys.executable, "-c", "print(6*7)"]})
    assert out.startswith("exit code 0") and "42" in out
    # A shell metacharacter is just an argument: nothing is interpreted.
    out = await ws.execute(
        "run_command", {"argv": [sys.executable, "-c", "import sys; print(sys.argv[1:])", "a;b"]}
    )
    assert "['a;b']" in out


def test_specs_follow_categories(ws: WorkspaceTools) -> None:
    names = {s.name for s in ws.specs_for(["read"])}
    assert names == {"read_file", "list_dir", "search", "finish"}
    assert "run_command" in {s.name for s in ws.specs_for(["read", "write", "shell"])}
