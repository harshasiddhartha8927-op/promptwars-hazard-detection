from __future__ import annotations

import asyncio
import json

import pytest

from agents.dispatcher import DispatcherAgent
from agents.route_safety import RouteSafetyAgent
from core.decisions import DecisionLog
from core.event_bus import InMemoryEventBus
from core.models import DemandPoint, Vehicle, Warehouse
from core.state import WorldState
from simulation.seed import SimulationWorld
from simulation.simulator import Simulator


class FakeClock:
    def __init__(self, initial: float = 0.0) -> None:
        self.now = initial

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.asyncio
async def test_end_to_end_hazard_triggers_reroute_avoiding_flood() -> None:
    bus = InMemoryEventBus()
    decision_log = DecisionLog()

    # Scenario where initial optimal route for veh-1 goes directly to dp-hospital-1
    # across the Dambovita bridge, then to dp-north.
    # Once the bridge floods at T+60s, the rerouted plan must go dp-north -> dp-hospital-1.
    warehouses = [Warehouse(id="wh-1", lat=44.4320, lon=26.0600, stock={"water": 5000.0})]
    vehicles = [
        Vehicle(id="veh-1", lat=44.4320, lon=26.0600, capacity_kg=2000.0, status="en_route")
    ]
    demand_points = [
        DemandPoint(
            id="dp-hospital-1",
            lat=44.4355,
            lon=26.0825,
            needs={"water": 300.0},
            priority=5,
        ),
        DemandPoint(
            id="dp-north",
            lat=44.4550,
            lon=26.0720,
            needs={"water": 200.0},
            priority=3,
        ),
    ]

    world = SimulationWorld(
        warehouses=warehouses,
        vehicles=vehicles,
        demand_points=demand_points,
        vehicle_targets={"veh-1": (44.4355, 26.0825)},
    )
    state = WorldState(
        warehouses=warehouses,
        vehicles=vehicles,
        demand_points=demand_points,
    )

    route_safety = RouteSafetyAgent(state=state, event_bus=bus, decision_log=decision_log)
    dispatcher = DispatcherAgent(state=state, event_bus=bus, decision_log=decision_log)

    rejected_events: list[dict] = []
    approved_events: list[dict] = []

    async def collect(stream: str, target: list[dict]) -> None:
        async for payload in bus.subscribe(stream):
            target.append(payload)

    tasks = [
        asyncio.create_task(state.run(bus)),
        asyncio.create_task(route_safety.run()),
        asyncio.create_task(dispatcher.run()),
        asyncio.create_task(collect("route.rejected", rejected_events)),
        asyncio.create_task(collect("route.approved", approved_events)),
    ]

    await asyncio.sleep(0.05)
    assert len(approved_events) >= 1

    clock = FakeClock(initial=0.0)
    sim = Simulator(
        world=world,
        event_bus=bus,
        time_fn=clock,
        hazard_trigger_seconds=60.0,
        step_deg=0.0,  # keep veh-1 at start for deterministic leg check
    )

    # T+0s: no hazard yet
    sim.step()
    await asyncio.sleep(0.02)
    assert len(rejected_events) == 0

    # T+60s: flood hazard fires -> route.rejected -> dispatcher re-plans -> route.approved
    clock.advance(60.0)
    sim.step()
    await asyncio.sleep(0.1)

    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    assert len(rejected_events) >= 1
    assert rejected_events[0]["hazard_id"] == "hazard-flood-bridge-1"

    # Rerouted plan must be safe against all active hazards
    final_route = state.active_routes["veh-1"]
    is_safe, hazard_id, _reason = route_safety.check_route(
        final_route, list(state.hazards.values())
    )
    assert is_safe is True
    assert hazard_id is None

    # Each route_id gets exactly one approval or rejection per hazard event
    # (1 startup approval + 1 post-hazard rejection + 1 post-reroute approval = 3 total)
    assert len(rejected_events) == 1
    assert len(approved_events) == 2

    # Hospital (dp-hospital-1) is still served by a safe route after the flood
    hospital_served = any(
        any(s.demand_point_id == "dp-hospital-1" for s in r.stops)
        and route_safety.check_route(r, list(state.hazards.values()))[0]
        for r in state.active_routes.values()
    )
    assert hospital_served is True

    # Decision log should have records and export valid JSON
    assert len(decision_log.records) >= 4
    exported = json.loads(decision_log.to_json())
    assert isinstance(exported, list)


@pytest.mark.asyncio
async def test_enclosed_stop_is_marked_unserviceable() -> None:
    from core.models import HazardZone

    bus = InMemoryEventBus()
    decision_log = DecisionLog()
    warehouses = [Warehouse(id="wh-1", lat=44.4320, lon=26.0600, stock={"water": 5000.0})]
    vehicles = [
        Vehicle(id="veh-1", lat=44.4320, lon=26.0600, capacity_kg=2000.0, status="en_route")
    ]
    demand_points = [
        DemandPoint(
            id="dp-hospital-1",
            lat=44.4355,
            lon=26.0825,
            needs={"water": 300.0},
            priority=5,
        ),
    ]
    # Hazard polygon that completely encloses dp-hospital-1 (44.4355, 26.0825)
    enclosing_hazard = HazardZone(
        id="haz-enclosing",
        polygon=[
            (44.430, 26.078),
            (44.430, 26.088),
            (44.440, 26.088),
            (44.440, 26.078),
        ],
        type="flood",
        severity=5,
    )

    state = WorldState(
        warehouses=warehouses,
        vehicles=vehicles,
        demand_points=demand_points,
        hazards=[enclosing_hazard],
    )
    dispatcher = DispatcherAgent(state=state, event_bus=bus, decision_log=decision_log)

    unserviceable_events: list[dict] = []

    async def collect() -> None:
        async for payload in bus.subscribe("route.unserviceable"):
            unserviceable_events.append(payload)

    task = asyncio.create_task(collect())
    await asyncio.sleep(0)

    dispatcher.plan_and_publish(trigger="startup")
    await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert len(unserviceable_events) == 1
    assert unserviceable_events[0]["route_id"] == "veh-1"
    assert "No safe route or detour exists" in unserviceable_events[0]["reason"]

