from __future__ import annotations

from core.models import DemandPoint, HazardZone, Vehicle, Warehouse
from optimizer.planner import plan_routes


def test_empty_fleet_returns_empty_routes() -> None:
    wh = [Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 1000.0})]
    dps = [DemandPoint(id="dp-1", lat=44.435, lon=26.09, needs={"water": 200.0}, priority=5)]
    routes = plan_routes(wh, [], dps, hazards=[])
    assert routes == {}


def test_hazard_enclosing_warehouse_still_plans_routes() -> None:
    wh = [Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 1000.0})]
    veh = [Vehicle(id="veh-1", lat=44.45, lon=26.06, capacity_kg=1000.0)]
    dps = [DemandPoint(id="dp-1", lat=44.46, lon=26.08, needs={"water": 200.0}, priority=5)]
    hazard = HazardZone(
        id="haz-wh",
        polygon=[(44.42, 26.09), (44.42, 26.11), (44.44, 26.11), (44.44, 26.09)],
        type="flood",
        severity=5,
    )
    routes = plan_routes(wh, veh, dps, hazards=[hazard])
    assert [s.demand_point_id for s in routes["veh-1"].stops] == ["dp-1"]
