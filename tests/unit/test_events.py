from __future__ import annotations

import asyncio

from sqlalchemy.orm import Session, sessionmaker

from sads.orchestrator.events import EventBus, EventMessage, record_event


def _commit_event(factory: sessionmaker[Session], topic: str, *, rollback: bool = False) -> None:
    with factory() as session:
        record_event(session, topic, {"k": 1}, project_id="p1")
        if rollback:
            session.flush()
            session.rollback()
        else:
            session.commit()


async def test_committed_events_are_delivered_from_worker_threads(
    session_factory: sessionmaker[Session],
) -> None:
    bus = EventBus()
    bus.install(session_factory)
    sub = bus.subscribe()

    await asyncio.to_thread(_commit_event, session_factory, "task.created")
    msg = await asyncio.wait_for(sub.queue.get(), timeout=2)

    assert msg.topic == "task.created"
    assert msg.project_id == "p1"
    assert msg.payload == {"k": 1}
    assert msg.seq >= 1


async def test_rolled_back_events_are_never_delivered(
    session_factory: sessionmaker[Session],
) -> None:
    bus = EventBus()
    bus.install(session_factory)
    sub = bus.subscribe()

    await asyncio.to_thread(_commit_event, session_factory, "ghost", rollback=True)
    await asyncio.to_thread(_commit_event, session_factory, "real")

    msg = await asyncio.wait_for(sub.queue.get(), timeout=2)
    assert msg.topic == "real"
    assert sub.queue.empty()


async def test_topic_filter(session_factory: sessionmaker[Session]) -> None:
    bus = EventBus()
    bus.install(session_factory)
    only_runs = bus.subscribe(topics={"run.started"})

    await asyncio.to_thread(_commit_event, session_factory, "task.created")
    await asyncio.to_thread(_commit_event, session_factory, "run.started")

    msg = await asyncio.wait_for(only_runs.queue.get(), timeout=2)
    assert msg.topic == "run.started"


async def test_slow_consumer_drops_oldest() -> None:
    from sads.db.types import utcnow

    bus = EventBus()
    sub = bus.subscribe(maxsize=2)
    for seq in (1, 2, 3):
        bus.publish(EventMessage(seq=seq, ts=utcnow(), topic="t", project_id=None, payload={}))
    await asyncio.sleep(0.05)
    assert sub.dropped == 1
    assert [sub.queue.get_nowait().seq, sub.queue.get_nowait().seq] == [2, 3]


async def test_unsubscribe_stops_delivery() -> None:
    from sads.db.types import utcnow

    bus = EventBus()
    sub = bus.subscribe()
    bus.unsubscribe(sub)
    bus.publish(EventMessage(seq=1, ts=utcnow(), topic="t", project_id=None, payload={}))
    await asyncio.sleep(0.05)
    assert sub.queue.empty()
