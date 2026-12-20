"""Scheduler process used by the crash-recovery test. It leases work, writes a marker
file once its handler is running, then blocks until it is killed."""

import asyncio
import sys
from pathlib import Path

from sads.core.enums import TaskState
from sads.db.session import create_db_engine, create_session_factory
from sads.orchestrator.scheduler import Lease, Scheduler, SchedulerConfig, StageOutcome


async def main(url: str, marker: Path) -> None:
    factory = create_session_factory(create_db_engine(url))

    async def agent(lease: Lease) -> StageOutcome:
        marker.write_text(lease.owner, encoding="utf-8")
        await asyncio.sleep(3600)
        return StageOutcome.ok(TaskState.GATING)

    config = SchedulerConfig(max_concurrency=1, lease_seconds=3600, heartbeat_seconds=600)
    await Scheduler(factory, {TaskState.READY: agent}, config).run_forever(asyncio.Event())


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], Path(sys.argv[2])))
