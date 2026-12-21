"""``sads run`` sends webhook notices: real scheduler process, real mission, a real HTTP
receiver. The address comes from an environment variable, as a user would set it."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.helpers.e2e import Sads, calc_repo, wait_for
from tests.helpers.webhook import webhook_receiver


@pytest.fixture
def sads(tmp_path: Path) -> Iterator[Sads]:
    driver = Sads(tmp_path)
    try:
        yield driver
    finally:
        driver.close()


def test_the_scheduler_posts_a_notice_when_a_plan_waits(sads: Sads, tmp_path: Path) -> None:
    repo = calc_repo(tmp_path / "calc")
    sads.cli("init")
    sads.cli("project", "add", str(repo))
    with webhook_receiver() as hook:
        sads.env["SADS_TEST_HOOK"] = hook.url
        sads.cli("notify", "add", "team", "--kind", "slack", "--url-ref", "env://SADS_TEST_HOOK")
        scheduler = sads.start("scheduler", "-m", "sads.cli", "run")

        def cursor_ready() -> bool:  # the relay's first round: it starts after the history
            with sqlite3.connect(sads.home / "sads.db") as db:
                return bool(db.execute("select count(*) from notification_cursors").fetchone()[0])

        wait_for("the relay to start", cursor_ready, 120, scheduler)
        created = sads.cli("mission", "create", "calc", "Add subtraction").stdout
        mid = re.search(r"[0-9a-f]{32}", created).group(0)  # type: ignore[union-attr]
        plan = tmp_path / "plan.json"
        plan.write_text(
            json.dumps(
                {"tasks": [{"key": "sub", "role": "backend-engineer", "title": "Add subtract"}]}
            ),
            encoding="utf-8",
        )
        sads.cli("mission", "plan", mid, str(plan))
        wait_for("the notice", lambda: hook.received, 60, scheduler)
        (body,) = hook.received
        assert body["text"].startswith("*[calc] Plan ready for approval*\n1 tasks proposed")
        assert f"#/missions/{mid}|Open in SADS>" in body["text"]
        assert "last sent" in sads.cli("notify", "list").stdout
