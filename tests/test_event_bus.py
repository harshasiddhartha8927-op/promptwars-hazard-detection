from __future__ import annotations

import asyncio

import pytest

from core.event_bus import InMemoryEventBus, get_event_bus


def test_get_event_bus_defaults_to_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EVENT_BUS", raising=False)
    bus = get_event_bus()
    assert isinstance(bus, InMemoryEventBus)


@pytest.mark.asyncio
async def test_in_memory_bus_publish_and_subscribe() -> None:
    bus = InMemoryEventBus()
    received: list[dict] = []

    async def consumer() -> None:
        async for event in bus.subscribe("vehicle.position"):
            received.append(event)
            if len(received) == 2:
                break

    task = asyncio.create_task(consumer())
    await asyncio.sleep(0)

    bus.publish("vehicle.position", {"vehicle_id": "veh-1", "lat": 44.43})
    bus.publish("hazard.updated", {"id": "haz-1"})  # different stream, ignored
    bus.publish("vehicle.position", {"vehicle_id": "veh-2", "lat": 44.44})

    await asyncio.wait_for(task, timeout=1.0)
    assert received == [
        {"vehicle_id": "veh-1", "lat": 44.43},
        {"vehicle_id": "veh-2", "lat": 44.44},
    ]


@pytest.mark.asyncio
async def test_in_memory_bus_multiple_subscribers() -> None:
    bus = InMemoryEventBus()
    sub1_events: list[dict] = []
    sub2_events: list[dict] = []

    async def consumer(target: list[dict]) -> None:
        async for event in bus.subscribe("hazard.updated"):
            target.append(event)
            if len(target) == 1:
                break

    t1 = asyncio.create_task(consumer(sub1_events))
    t2 = asyncio.create_task(consumer(sub2_events))
    await asyncio.sleep(0)

    payload = {"id": "hazard-flood-1", "severity": 4}
    bus.publish("hazard.updated", payload)

    await asyncio.wait_for(asyncio.gather(t1, t2), timeout=1.0)
    assert sub1_events == [payload]
    assert sub2_events == [payload]
