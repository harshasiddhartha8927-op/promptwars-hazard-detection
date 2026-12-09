from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from agents.comms import CommsAgent
from agents.dispatcher import DispatcherAgent
from agents.procurement import ProcurementAgent
from core.decisions import DecisionLog
from core.event_bus import InMemoryEventBus
from core.models import DemandPoint, Vehicle, Warehouse
from core.state import WorldState


def test_coverage_pct_never_exceeds_100_on_over_delivery() -> None:
    from api.main import app, runtime

    with TestClient(app) as client:
        client.post("/scenario/reset")
        time.sleep(0.05)

        # Over-deliver to dp-hospital-1
        for _ in range(10):
            runtime.state.vehicles["veh-1"].load["water"] = 5000.0
            runtime.state.apply_delivery_completed(
                {
                    "vehicle_id": "veh-1",
                    "demand_point_id": "dp-hospital-1",
                    "quantities": {"water": 5000.0},
                    "elapsed_s": 60.0,
                }
            )

        kpis = client.get("/kpis").json()
        assert kpis["coverage_pct"] <= 100.0


def test_quiet_scenario_no_repeated_route_approved() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    state = WorldState(
        warehouses=[Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 5000.0})],
        vehicles=[Vehicle(id="veh-1", lat=44.43, lon=26.08, capacity_kg=1000.0)],
        demand_points=[
            DemandPoint(id="dp-1", lat=44.435, lon=26.09, needs={"water": 200.0}, priority=5)
        ],
    )
    dispatcher = DispatcherAgent(state=state, event_bus=bus, decision_log=log)

    proposed: list[dict] = []

    async def run_test() -> None:
        async def collect() -> None:
            async for p in bus.subscribe("route.proposed"):
                proposed.append(p)

        t = asyncio.create_task(collect())
        await asyncio.sleep(0)
        dispatcher.plan_and_publish("startup")
        dispatcher.plan_and_publish("identical-replan")
        await asyncio.sleep(0.02)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)

    asyncio.run(run_test())
    assert len(proposed) == 1


@pytest.mark.asyncio
async def test_duplicate_inventory_low_ignored_while_pending() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    state = WorldState()
    procurement = ProcurementAgent(
        state=state, event_bus=bus, decision_log=log, approval_threshold_usd=10_000.0, reorder_qty=6_000.0
    )
    approvals: list[dict] = []

    async def collect() -> None:
        async for p in bus.subscribe("approval.requested"):
            approvals.append(p)

    t1 = asyncio.create_task(procurement.run())
    t2 = asyncio.create_task(collect())
    await asyncio.sleep(0.01)

    bus.publish("inventory.low", {"warehouse_id": "wh-1", "item": "water", "remaining": 0.0, "shortfall": 500.0})
    bus.publish("inventory.low", {"warehouse_id": "wh-1", "item": "water", "remaining": 0.0, "shortfall": 500.0})
    await asyncio.sleep(0.05)

    t1.cancel()
    t2.cancel()
    await asyncio.gather(t1, t2, return_exceptions=True)
    assert len(approvals) == 1
