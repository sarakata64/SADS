"""Test double: a scripted OpenAI-compatible chat server, run as its own process.

Usage: python tests/helpers/scripted_llm_server.py <state_dir>

It binds 127.0.0.1 on a free port and writes the port to ``<state_dir>/port``. Every
answer is chosen from the conversation SADS sends, so the server keeps no per-agent
state and concurrent agents cannot disturb each other:

* the first user message says what is asked (planning, review, or a ``# Task:``);
* the number of assistant messages already in the conversation is the turn index.

It plays the mission of ``tests/e2e/test_mission_e2e.py`` on the ``calc`` fixture:

* planning: two independent tasks (subtract, multiply) and a documentation task that
  depends on both;
* multiply: the first attempt is wrong (its own test fails the gate); once the prompt
  carries "## Previous attempt failed" it writes the correct code;
* documentation: the first time it reaches its last turn, the server writes
  ``<state_dir>/held`` and does not answer until ``<state_dir>/release`` exists, so the
  test can kill the scheduler while the agent is mid-task;
* review: looks at the workspace, then approves.

Each request is appended to ``<state_dir>/requests.jsonl`` (kind, turn, time) so the
test can check what the agents were actually asked.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

PLAN: dict[str, Any] = {
    "summary": "Two independent operations, then their documentation.",
    "tasks": [
        {
            "key": "subtract",
            "role": "backend-engineer",
            "title": "Add subtraction",
            "spec": "Add calc/sub.py with subtract(a, b) and a unittest for it.",
            "acceptance_criteria": ["subtract(5, 3) == 2", "unit gate passes"],
        },
        {
            "key": "multiply",
            "role": "backend-engineer",
            "title": "Add multiplication",
            "spec": "Add calc/mul.py with multiply(a, b) and a unittest for it.",
            "acceptance_criteria": ["multiply(4, 3) == 12", "unit gate passes"],
        },
        {
            "key": "docs",
            "role": "documentation-agent",
            "title": "Document the operations",
            "spec": "Write docs/operations.md listing every operation of the calc package.",
            "depends_on": ["subtract", "multiply"],
        },
    ],
}

SUB = "def subtract(a: int, b: int) -> int:\n    return a - b\n"
SUB_TEST = (
    "import unittest\n\nfrom calc.sub import subtract\n\n\n"
    "class SubTest(unittest.TestCase):\n"
    "    def test_subtract(self) -> None:\n"
    "        self.assertEqual(subtract(5, 3), 2)\n"
)
MUL_WRONG = "def multiply(a: int, b: int) -> int:\n    return a + b\n"
MUL = "def multiply(a: int, b: int) -> int:\n    return a * b\n"
MUL_TEST = (
    "import unittest\n\nfrom calc.mul import multiply\n\n\n"
    "class MulTest(unittest.TestCase):\n"
    "    def test_multiply(self) -> None:\n"
    "        self.assertEqual(multiply(4, 3), 12)\n"
)
DOCS = "# Operations\n\n- `add(a, b)`\n- `subtract(a, b)`\n- `multiply(a, b)`\n"
REVIEW = {
    "verdict": "approve",
    "summary": "Small, tested change; nothing blocking.",
    "findings": [
        {"severity": "advisory", "file": "README.md", "line": 1, "message": "Mention it."}
    ],
}

Script = list[tuple[str, Any]]


def calls(*items: tuple[str, dict[str, Any]]) -> tuple[str, Any]:
    return ("tools", list(items))


def write(path: str, content: str) -> tuple[str, dict[str, Any]]:
    return ("write_file", {"path": path, "content": content})


def finish(summary: str) -> tuple[str, Any]:
    return calls(("finish", {"summary": summary}))


def script_for(prompt: str) -> tuple[str, Script]:
    if prompt.startswith("# Mission goal"):
        return "plan", [("text", json.dumps(PLAN))]
    if prompt.startswith("# Review a change"):
        return "review", [calls(("list_dir", {"path": "."})), ("text", json.dumps(REVIEW))]
    if prompt.startswith("# Task: Add subtraction"):
        return "subtract", [
            calls(write("calc/sub.py", SUB), write("tests/test_sub.py", SUB_TEST)),
            calls(
                (
                    "run_command",
                    {"argv": [sys.executable, "-m", "unittest", "discover", "-s", "tests"]},
                )
            ),
            finish("Added calc/sub.py and its test; unittest passes."),
        ]
    if prompt.startswith("# Task: Add multiplication"):
        if "## Previous attempt failed" in prompt:
            return "multiply-fix", [
                calls(write("calc/mul.py", MUL)),
                finish("Fixed multiply: it added instead of multiplying."),
            ]
        return "multiply", [
            calls(write("calc/mul.py", MUL_WRONG), write("tests/test_mul.py", MUL_TEST)),
            finish("Added calc/mul.py and its test."),
        ]
    if prompt.startswith("# Task: Document the operations"):
        return "docs", [
            calls(write("docs/operations.md", DOCS)),
            finish("Wrote docs/operations.md."),
        ]
    return "unknown", []


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, state: Path) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.state = state
        self.lock = threading.Lock()
        self.held = False


class Handler(BaseHTTPRequestHandler):
    server: Server

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        messages = body["messages"]
        prompt = next(m["content"] for m in messages if m["role"] == "user")
        turn = sum(1 for m in messages if m["role"] == "assistant")
        kind, script = script_for(prompt)
        self._record({"kind": kind, "turn": turn, "model": body["model"], "t": time.time()})
        if kind == "docs" and turn == len(script) - 1:
            self._hold_once()
        if turn >= len(script):
            self._send(500, {"error": {"message": f"script exhausted for {kind}"}})
            return
        time.sleep(0.3)  # keep agents in flight long enough to overlap
        what, value = script[turn]
        if what == "text":
            message: dict[str, Any] = {"role": "assistant", "content": value}
        else:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call_{kind}_{turn}_{i}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                    for i, (name, args) in enumerate(value)
                ],
            }
        self._send(
            200,
            {
                "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100},
            },
        )

    def _hold_once(self) -> None:
        with self.server.lock:
            if self.server.held:
                return
            self.server.held = True
        (self.server.state / "held").write_text("held", encoding="utf-8")
        deadline = time.monotonic() + 300
        while not (self.server.state / "release").exists() and time.monotonic() < deadline:
            time.sleep(0.1)

    def _record(self, entry: dict[str, Any]) -> None:
        with self.server.lock, (self.server.state / "requests.jsonl").open("a") as f:
            f.write(json.dumps(entry) + "\n")

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:  # the client was killed while the answer was held
            pass


def main() -> int:
    state = Path(sys.argv[1])
    state.mkdir(parents=True, exist_ok=True)
    server = Server(state)
    tmp = state / "port.tmp"
    tmp.write_text(str(server.server_address[1]), encoding="utf-8")
    tmp.replace(state / "port")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
