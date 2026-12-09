from __future__ import annotations

import asyncio

from agents.comms import CommsAgent
from agents.demand import DemandAgent
from agents.dispatcher import DispatcherAgent
from agents.inventory import InventoryAgent
from agents.procurement import ProcurementAgent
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
    inventory = InventoryAgent(state=state, event_bus=bus, decision_log=decision_log, low_threshold=500.0)
    demand = DemandAgent(state=state, event_bus=bus, decision_log=decision_log)
    procurement = ProcurementAgent(
        state=state,
        event_bus=bus,
        decision_log=decision_log,
        approval_threshold_usd=10_000.0,
        reorder_qty=6_000.0,
    )
    comms = CommsAgent(event_bus=bus, decision_log=decision_log, state=state)

    async def log_stream(stream: str, label: str) -> None:
        async for payload in bus.subscribe(stream):
            if stream == "hazard.updated":
                print(f"[{label}] T+60s hazard fired: {payload['id']} ({payload['type']})")
            elif stream == "route.proposed":
                stops = [s["demand_point_id"] for s in payload["route"]["stops"]]
                assigned = {
                    s.demand_point_id
                    for r in state.active_routes.values()
                    for s in r.stops
                }
                all_covered = all(
                    dp_id in assigned
                    for dp_id, dp in state.demand_points.items()
                    if sum(dp.needs.values()) > 0
                )
                note = " (surplus vehicle; all demand points covered)" if (not stops and all_covered) else ""
                print(f"[{label}] {payload['route_id']} -> stops={stops}{note}")
            elif stream in ("route.approved", "route.rejected", "route.unserviceable"):
                print(f"[{label}] {payload['route_id']}: {payload['reason']}")
            elif stream == "inventory.low":
                print(f"[{label}] {payload['warehouse_id']} {payload['item']} remaining={payload['remaining']}")
            elif stream == "approval.requested":
                print(f"[{label}] {payload['approval_id']}: {payload['reason']}")
            elif stream == "procurement.order":
                print(f"[{label}] {payload['order_id']} qty={payload['quantity']} ${payload['total_cost_usd']}")
            elif stream == "demand.updated":
                print(f"[{label}] {payload['demand_point_id']} needs={payload['needs']}")
            elif stream == "notification.sent":
                print(f"[{label}] [{payload['channel']}] -> {payload['recipient']}: {payload['message']}")

    async def auto_approve() -> None:
        async for payload in bus.subscribe("approval.requested"):
            approval_id = payload["approval_id"]
            await asyncio.sleep(0)
            print(f"[AUTO-APPROVAL] Waiting 3s before approving {approval_id}...")
            await asyncio.sleep(3.0)
            bus.publish("approval.resolved", {"approval_id": approval_id, "approved": True})
            print(f"[AUTO-APPROVAL] Approved {approval_id}")

    tasks = [
        asyncio.create_task(state.run(bus)),
        asyncio.create_task(route_safety.run()),
        asyncio.create_task(dispatcher.run()),
        asyncio.create_task(inventory.run()),
        asyncio.create_task(demand.run()),
        asyncio.create_task(procurement.run()),
        asyncio.create_task(comms.run()),
        asyncio.create_task(auto_approve()),
        asyncio.create_task(log_stream("route.proposed", "ROUTE PROPOSED")),
        asyncio.create_task(log_stream("route.approved", "ROUTE APPROVED")),
        asyncio.create_task(log_stream("route.rejected", "ROUTE REJECTED")),
        asyncio.create_task(log_stream("route.unserviceable", "ROUTE UNSERVICEABLE")),
        asyncio.create_task(log_stream("hazard.updated", "HAZARD")),
        asyncio.create_task(log_stream("inventory.low", "INVENTORY LOW")),
        asyncio.create_task(log_stream("approval.requested", "APPROVAL REQUESTED")),
        asyncio.create_task(log_stream("procurement.order", "PROCUREMENT ORDER")),
        asyncio.create_task(log_stream("demand.updated", "DEMAND UPDATED")),
        asyncio.create_task(log_stream("notification.sent", "NOTIFICATION")),
    ]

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

    # T+60s: hazard fires -> route.rejected -> dispatcher re-plans -> route.approved
    sim_time = 60.0
    sim.step()
    await asyncio.sleep(0.1)

    # Trigger a shortfall on wh-1 water -> inventory.low -> approval.requested -> 3s auto-approval -> procurement.order
    wh1 = state.warehouses["wh-1"]
    bus.publish("dispatch.assigned", {"warehouse_id": "wh-1", "items": {"water": wh1.stock["water"]}})
    await asyncio.sleep(3.2)

    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    print(f"\nTotal decisions logged: {len(decision_log.records)}")


def main() -> None:
    asyncio.run(run_flood_demo())


if __name__ == "__main__":
    main()
