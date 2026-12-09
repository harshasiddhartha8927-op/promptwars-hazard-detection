from __future__ import annotations

import asyncio
import time

from fastapi.testclient import TestClient

from agents.inventory import InventoryAgent
from agents.procurement import ProcurementAgent
from core.decisions import DecisionLog
from core.event_bus import InMemoryEventBus
from core.models import DemandPoint, Vehicle, Warehouse
from core.state import WorldState


def test_never_deliver_beyond_remaining_need_and_removes_completed_route() -> None:
    from optimizer.planner import RouteStop, VehicleRoute

    state = WorldState(
        vehicles=[Vehicle(id="veh-1", lat=44.43, lon=26.06, capacity_kg=1000.0, load={"water": 500.0})],
        demand_points=[DemandPoint(id="dp-1", lat=44.435, lon=26.08, needs={"water": 150.0}, priority=5)],
        active_routes={
            "veh-1": VehicleRoute(
                vehicle_id="veh-1",
                stops=[RouteStop(demand_point_id="dp-1", lat=44.435, lon=26.08)],
            )
        },
    )

    delivered = state.apply_delivery_completed(
        {
            "vehicle_id": "veh-1",
            "demand_point_id": "dp-1",
            "quantities": {"water": 500.0},
            "elapsed_s": 60.0,
        }
    )
    assert delivered["water"] == 150.0
    assert state.demand_points["dp-1"].needs["water"] == 0.0
    assert "veh-1" not in state.active_routes


def test_denied_approval_publishes_shortfall_unresolved() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    state = WorldState(warehouses=[Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 0.0})])
    procurement = ProcurementAgent(state=state, event_bus=bus, decision_log=log, approval_threshold_usd=10_000.0, reorder_qty=6_000.0)

    unresolved: list[dict] = []

    async def run_test() -> None:
        async def collect() -> None:
            async for p in bus.subscribe("shortfall.unresolved"):
                unresolved.append(p)

        t = asyncio.create_task(collect())
        await asyncio.sleep(0)
        procurement.handle_inventory_low({"warehouse_id": "wh-1", "item": "water", "remaining": 0.0, "shortfall": 500.0})
        procurement.handle_approval_resolved({"approval_id": "apr-wh-1-water", "approved": False})
        await asyncio.sleep(0.02)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)

    asyncio.run(run_test())
    assert len(unresolved) == 1
    assert unresolved[0]["item"] == "water"


def test_comms_receives_events_after_reset() -> None:
    from api.main import app

    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["stream"] == "state.snapshot"

            res = client.post("/scenario/reset")
            assert res.status_code == 200
            time.sleep(0.1)

            # Trigger hazard so CommsAgent / RouteSafetyAgent emit events on the restarted runtime
            client.post("/scenario/trigger-hazard")
            streams = set()
            for _ in range(15):
                msg = ws.receive_json()
                streams.add(msg["stream"])
                if "notification.sent" in streams:
                    break
            assert "notification.sent" in streams
