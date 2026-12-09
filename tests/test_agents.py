from __future__ import annotations

import asyncio

import pytest

from agents.comms import CommsAgent
from agents.demand import DemandAgent
from agents.inventory import InventoryAgent
from agents.procurement import ProcurementAgent
from core.decisions import DecisionLog
from core.event_bus import InMemoryEventBus
from core.models import DemandPoint, HazardZone, Warehouse
from core.state import WorldState


def test_inventory_agent_deducts_and_never_below_zero() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    state = WorldState(warehouses=[Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 600.0})])
    agent = InventoryAgent(state=state, event_bus=bus, decision_log=log, low_threshold=500.0)

    agent.handle_dispatch_assigned({"warehouse_id": "wh-1", "items": {"water": 1000.0}})
    assert state.warehouses["wh-1"].stock["water"] == 0.0


def test_demand_agent_formula_and_field_report() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    dp = DemandPoint(id="dp-1", lat=44.435, lon=26.075, needs={}, priority=5)
    state = WorldState(demand_points=[dp])
    agent = DemandAgent(state=state, event_bus=bus, decision_log=log, zone_populations={"dp-1": 100})

    needs_clear = agent.compute_needs(population=100, severity=4, near_hazard=False)
    needs_hazard = agent.compute_needs(population=100, severity=4, near_hazard=True)
    assert needs_hazard["water"] == needs_clear["water"] * 1.5

    agent.handle_field_report({"text": "Bridge collapsed near hospital", "source": "medic-1"})
    assert len(agent.field_reports) == 1


@pytest.mark.asyncio
async def test_procurement_no_order_before_approval() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    state = WorldState()
    procurement = ProcurementAgent(
        state=state,
        event_bus=bus,
        decision_log=log,
        approval_threshold_usd=10_000.0,
        reorder_qty=6_000.0,  # 6000 * $2 = $12,000 > $10,000
    )

    approvals: list[dict] = []
    orders: list[dict] = []

    async def collect(stream: str, target: list[dict]) -> None:
        async for payload in bus.subscribe(stream):
            target.append(payload)

    t1 = asyncio.create_task(procurement.run())
    t2 = asyncio.create_task(collect("approval.requested", approvals))
    t3 = asyncio.create_task(collect("procurement.order", orders))
    await asyncio.sleep(0.01)

    bus.publish("inventory.low", {"warehouse_id": "wh-1", "item": "water", "remaining": 100.0, "shortfall": 400.0})
    await asyncio.sleep(0.05)

    assert len(approvals) == 1
    assert len(orders) == 0  # Must NOT place order before approval

    for t in (t1, t2, t3):
        t.cancel()
    await asyncio.gather(t1, t2, t3, return_exceptions=True)


@pytest.mark.asyncio
async def test_shortfall_approval_order_end_to_end() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    state = WorldState(warehouses=[Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 600.0})])

    inventory = InventoryAgent(state=state, event_bus=bus, decision_log=log, low_threshold=500.0)
    procurement = ProcurementAgent(
        state=state,
        event_bus=bus,
        decision_log=log,
        approval_threshold_usd=10_000.0,
        reorder_qty=6_000.0,
    )
    comms = CommsAgent(event_bus=bus, decision_log=log)

    approvals: list[dict] = []
    orders: list[dict] = []
    notifications: list[dict] = []

    async def collect(stream: str, target: list[dict]) -> None:
        async for payload in bus.subscribe(stream):
            target.append(payload)

    tasks = [
        asyncio.create_task(inventory.run()),
        asyncio.create_task(procurement.run()),
        asyncio.create_task(comms.run()),
        asyncio.create_task(collect("approval.requested", approvals)),
        asyncio.create_task(collect("procurement.order", orders)),
        asyncio.create_task(collect("notification.sent", notifications)),
    ]
    await asyncio.sleep(0)

    bus.publish("dispatch.assigned", {"warehouse_id": "wh-1", "items": {"water": 500.0}})
    await asyncio.sleep(0.05)

    assert len(approvals) == 1
    assert len(orders) == 0

    bus.publish("approval.resolved", {"approval_id": approvals[0]["approval_id"], "approved": True})
    await asyncio.sleep(0.05)

    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    assert len(orders) == 1
    assert orders[0]["warehouse_id"] == "wh-1"
    assert len(notifications) >= 3


def test_comms_empty_route_and_dedup_and_reroute_message() -> None:
    from core.models import Vehicle
    from optimizer.planner import RouteStop, VehicleRoute

    bus = InMemoryEventBus()
    log = DecisionLog()
    state = WorldState(
        vehicles=[
            Vehicle(id="veh-1", lat=44.43, lon=26.06, capacity_kg=1000.0),
            Vehicle(id="veh-3", lat=44.43, lon=26.06, capacity_kg=1000.0),
        ],
        active_routes={
            "veh-1": VehicleRoute(
                vehicle_id="veh-1",
                stops=[RouteStop(demand_point_id="dp-shelter-1", lat=44.44, lon=26.08)],
                total_distance_m=5000,
            ),
            "veh-3": VehicleRoute(vehicle_id="veh-3", stops=[], total_distance_m=0),
        },
    )
    comms = CommsAgent(event_bus=bus, decision_log=log, state=state, avg_speed_kmh=30.0)

    # (b) Empty-route vehicle gets no dispatch message
    comms.handle_route_approved({"route_id": "veh-3", "vehicle_id": "veh-3"})
    assert len(log.records) == 0

    # (d) Each vehicle gets at most one dispatch notification per route version
    comms.handle_route_approved({"route_id": "veh-1", "vehicle_id": "veh-1"})
    count_after_first = len(log.records)
    assert count_after_first == 2  # 1 driver + 1 destination
    comms.handle_route_approved({"route_id": "veh-1", "vehicle_id": "veh-1"})
    assert len(log.records) == count_after_first  # unchanged

    # (c) Reroute message names the hazard
    state.hazards["hazard-flood-bridge-1"] = HazardZone(
        id="hazard-flood-bridge-1",
        polygon=[(44.43, 26.07), (44.43, 26.08), (44.44, 26.08), (44.44, 26.07)],
        type="flood",
        severity=4,
    )
    state.active_routes["veh-1"] = VehicleRoute(
        vehicle_id="veh-1",
        stops=[RouteStop(demand_point_id="dp-hospital-1", lat=44.435, lon=26.082)],
        total_distance_m=7500,
    )
    comms.handle_route_approved({"route_id": "veh-1", "vehicle_id": "veh-1"})
    driver_rec = log.records[-2]
    assert "hazard-flood-bridge-1" in driver_rec.reasoning
    assert "dp-hospital-1" in driver_rec.reasoning

