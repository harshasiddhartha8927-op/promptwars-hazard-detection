from __future__ import annotations

import time
from fastapi.testclient import TestClient

from api.main import app, runtime


def test_get_state_shape() -> None:
    with TestClient(app) as client:
        resp = client.get("/state")
        assert resp.status_code == 200
        data = resp.json()
        assert set(data.keys()) >= {
            "hazards",
            "vehicles",
            "warehouses",
            "demand_points",
            "routes",
        }
        assert len(data["warehouses"]) == 3
        assert len(data["vehicles"]) == 5
        assert len(data["demand_points"]) == 4


def test_approval_flow_via_endpoint() -> None:
    with TestClient(app) as client:
        runtime.bus.publish(
            "inventory.low",
            {
                "warehouse_id": "wh-1",
                "item": "water",
                "remaining": 100.0,
                "threshold": 500.0,
                "shortfall": 400.0,
            },
        )
        time.sleep(0.05)

        state = client.get("/state").json()
        assert len(state["pending_approvals"]) >= 1
        approval_id = state["pending_approvals"][0]["approval_id"]

        resp = client.post(f"/approvals/{approval_id}/approve")
        assert resp.status_code == 200
        assert resp.json()["approved"] is True
        time.sleep(0.05)

        decisions = client.get("/decisions").json()
        assert any(
            d["agent"] == "procurement"
            and d["output"].get("event") == "procurement.order"
            for d in decisions
        )


def test_websocket_receives_hazard_event() -> None:
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            snapshot = ws.receive_json()
            assert snapshot["stream"] == "state.snapshot"

            resp = client.post("/scenario/trigger-hazard")
            assert resp.status_code == 200

            found_hazard = False
            for _ in range(20):
                msg = ws.receive_json()
                if msg["stream"] == "hazard.updated":
                    found_hazard = True
                    assert msg["payload"]["id"] == "hazard-flood-bridge-1"
                    break
            assert found_hazard is True


def test_kpis_coverage_and_delivery_cap() -> None:
    with TestClient(app) as client:
        kpis_before = client.get("/kpis").json()
        assert kpis_before["coverage_pct"] == 0.0

        # Vehicle cannot deliver more than it carries
        delivered = runtime.state.apply_delivery_completed(
            {
                "vehicle_id": "veh-1",
                "demand_point_id": "dp-hospital-1",
                "quantities": {"water": 99999.0},
                "elapsed_s": 120.0,
            }
        )
        assert delivered["water"] == 200.0  # veh-1 only carries 200.0 water

        kpis_after = client.get("/kpis").json()
        assert kpis_after["coverage_pct"] > 0.0
        assert kpis_after["avg_delivery_time_min"] > 0.0


def test_routes_avoided_after_flood() -> None:
    with TestClient(app) as client:
        client.post("/scenario/reset")
        time.sleep(0.05)
        resp = client.post("/scenario/trigger-hazard")
        assert resp.status_code == 200
        time.sleep(0.1)

        kpis = client.get("/kpis").json()
        assert kpis["routes_avoided_due_to_hazards"] >= 1
