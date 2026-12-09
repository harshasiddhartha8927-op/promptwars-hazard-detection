from __future__ import annotations

import math
from typing import Any, AsyncIterator

from core.event_bus import EventBus
from simulation.seed import create_seed_world
from simulation.simulator import Simulator


class FakeEventBus(EventBus):
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, stream: str, payload: dict[str, Any]) -> None:
        self.events.append((stream, payload))

    async def subscribe(self, stream: str) -> AsyncIterator[dict[str, Any]]:
        for s, payload in self.events:
            if s == stream:
                yield payload


class FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_seed_world_is_reproducible() -> None:
    world_a = create_seed_world(seed=42)
    world_b = create_seed_world(seed=42)

    assert len(world_a.warehouses) == 3
    assert len(world_a.vehicles) == 5
    assert len(world_a.demand_points) == 4
    assert any(dp.priority == 5 for dp in world_a.demand_points)

    assert world_a.warehouses == world_b.warehouses
    assert world_a.vehicles == world_b.vehicles
    assert world_a.demand_points == world_b.demand_points
    assert world_a.vehicle_targets == world_b.vehicle_targets


def test_vehicles_move_closer_to_targets() -> None:
    world = create_seed_world(seed=42)
    fake_bus = FakeEventBus()
    clock = FakeClock()
    sim = Simulator(world=world, event_bus=fake_bus, time_fn=clock)

    initial_distances = {
        v.id: math.hypot(
            world.vehicle_targets[v.id][0] - v.lat,
            world.vehicle_targets[v.id][1] - v.lon,
        )
        for v in world.vehicles
    }

    sim.step()

    for v in world.vehicles:
        target = world.vehicle_targets[v.id]
        new_dist = math.hypot(target[0] - v.lat, target[1] - v.lon)
        assert new_dist < initial_distances[v.id]

    position_events = [e for e in fake_bus.events if e[0] == "vehicle.position"]
    assert len(position_events) == 5


def test_hazard_fires_at_t_plus_60_seconds_with_fake_clock() -> None:
    world = create_seed_world(seed=42)
    fake_bus = FakeEventBus()
    clock = FakeClock(initial=100.0)
    sim = Simulator(
        world=world,
        event_bus=fake_bus,
        time_fn=clock,
        hazard_trigger_seconds=60.0,
    )

    # T+0s: should not trigger hazard
    res0 = sim.step()
    assert res0["hazard_triggered"] is False
    assert not any(e[0] == "hazard.updated" for e in fake_bus.events)

    # T+59s: still should not trigger hazard
    clock.advance(59.0)
    res59 = sim.step()
    assert res59["hazard_triggered"] is False
    assert not any(e[0] == "hazard.updated" for e in fake_bus.events)

    # T+60s: should trigger hazard once
    clock.advance(1.0)
    res60 = sim.step()
    assert res60["hazard_triggered"] is True
    hazard_events = [e for e in fake_bus.events if e[0] == "hazard.updated"]
    assert len(hazard_events) == 1

    payload = hazard_events[0][1]
    assert payload["type"] == "flood"
    assert len(payload["polygon"]) >= 3

    # T+62s: should not trigger a second time
    clock.advance(2.0)
    res62 = sim.step()
    assert res62["hazard_triggered"] is False
    assert len([e for e in fake_bus.events if e[0] == "hazard.updated"]) == 1
