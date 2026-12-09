from __future__ import annotations

import asyncio

from agents.dispatcher import DispatcherAgent
from agents.route_safety import RouteSafetyAgent
from core.decisions import DecisionLog
from core.event_bus import InMemoryEventBus
from core.state import WorldState
from simulation.seed import create_seed_world
from simulation.simulator import Simulator


async def run_flood_demo() -> None:
    bus = InMemoryEventBus()
    world = create_seed_world(seed=42)
    state = WorldState(
        warehouses=world.warehouses,
        vehicles=world.vehicles,
        demand_points=world.demand_points,
    )
    decision_log = DecisionLog()
    route_safety = RouteSafetyAgent(state=state, event_bus=bus, decision_log=decision_log)
    dispatcher = DispatcherAgent(state=state, event_bus=bus, decision_log=decision_log)

    async def log_stream(stream: str, label: str) -> None:
        async for payload in bus.subscribe(stream):
            if stream == "hazard.updated":
                print(f"[{label}] T+60s hazard fired: {payload['id']} ({payload['type']})")
            elif stream == "route.proposed":
                stops = [s["demand_point_id"] for s in payload["route"]["stops"]]
                note = " (surplus vehicle; 5 vehicles vs 4 demand points)" if not stops else ""
                print(f"[{label}] {payload['route_id']} -> stops={stops}{note}")
            elif stream in ("route.approved", "route.rejected", "route.unserviceable"):
                print(f"[{label}] {payload['route_id']}: {payload['reason']}")

    tasks = [
        asyncio.create_task(state.run(bus)),
        asyncio.create_task(route_safety.run()),
        asyncio.create_task(dispatcher.run()),
        asyncio.create_task(log_stream("route.proposed", "ROUTE PROPOSED")),
        asyncio.create_task(log_stream("route.approved", "ROUTE APPROVED")),
        asyncio.create_task(log_stream("route.rejected", "ROUTE REJECTED")),
        asyncio.create_task(log_stream("route.unserviceable", "ROUTE UNSERVICEABLE")),
        asyncio.create_task(log_stream("hazard.updated", "HAZARD")),
    ]

    # Yield so subscribers and initial dispatch run
    await asyncio.sleep(0.05)

    sim_time = 0.0
    sim = Simulator(
        world=world,
        event_bus=bus,
        time_fn=lambda: sim_time,
        hazard_trigger_seconds=60.0,
    )

    # T+0s
    sim.step()
    await asyncio.sleep(0.05)

    # T+60s: hazard fires -> route.rejected -> dispatcher re-plans -> route.approved/unserviceable
    sim_time = 60.0
    sim.step()
    await asyncio.sleep(0.1)

    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    print(f"\nTotal decisions logged: {len(decision_log.records)}")


def main() -> None:
    asyncio.run(run_flood_demo())


if __name__ == "__main__":
    main()
