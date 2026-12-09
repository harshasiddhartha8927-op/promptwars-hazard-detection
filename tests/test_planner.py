from __future__ import annotations

from core.models import DemandPoint, HazardZone, Vehicle, Warehouse
from optimizer.planner import plan_routes


def test_everything_fits() -> None:
    warehouses = [Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 2000.0})]
    vehicles = [Vehicle(id="veh-1", lat=44.43, lon=26.08, capacity_kg=1000.0)]
    demand_points = [
        DemandPoint(id="dp-1", lat=44.435, lon=26.09, needs={"water": 300.0}, priority=3),
        DemandPoint(id="dp-2", lat=44.440, lon=26.10, needs={"water": 400.0}, priority=5),
    ]

    routes = plan_routes(warehouses, vehicles, demand_points, hazards=[])
    route = routes["veh-1"]

    served_ids = {stop.demand_point_id for stop in route.stops}
    assert served_ids == {"dp-1", "dp-2"}
    assert route.total_load_kg == 700.0


def test_capacity_short_serves_hospital_first() -> None:
    warehouses = [Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 2000.0})]
    vehicles = [Vehicle(id="veh-1", lat=44.43, lon=26.08, capacity_kg=500.0)]
    demand_points = [
        # Shelter is closer, but priority 3
        DemandPoint(id="dp-shelter", lat=44.431, lon=26.081, needs={"water": 400.0}, priority=3),
        # Hospital is farther, but priority 5
        DemandPoint(id="dp-hospital", lat=44.450, lon=26.110, needs={"water": 400.0}, priority=5),
    ]

    routes = plan_routes(warehouses, vehicles, demand_points, hazards=[])
    route = routes["veh-1"]

    served_ids = [stop.demand_point_id for stop in route.stops]
    assert served_ids == ["dp-hospital"]
    assert route.total_load_kg == 400.0


def test_hazard_on_direct_leg_changes_order() -> None:
    warehouses = [Warehouse(id="wh-1", lat=44.43, lon=26.05, stock={"water": 2000.0})]
    vehicles = [Vehicle(id="veh-1", lat=44.43, lon=26.05, capacity_kg=1000.0)]
    demand_points = [
        DemandPoint(id="dp-A", lat=44.43, lon=26.07, needs={"water": 200.0}, priority=3),
        DemandPoint(id="dp-B", lat=44.45, lon=26.06, needs={"water": 200.0}, priority=3),
    ]

    # Without hazard: dp-A is closer (~1.59 km) than dp-B (~2.36 km), so dp-A -> dp-B
    routes_clear = plan_routes(warehouses, vehicles, demand_points, hazards=[])
    order_clear = [s.demand_point_id for s in routes_clear["veh-1"].stops]
    assert order_clear == ["dp-A", "dp-B"]

    # Place flood polygon between veh-1 (44.43, 26.05) and dp-A (44.43, 26.07)
    hazard = HazardZone(
        id="haz-bridge",
        polygon=[
            (44.425, 26.058),
            (44.425, 26.062),
            (44.435, 26.062),
            (44.435, 26.058),
        ],
        type="flood",
        severity=4,
    )

    routes_hazard = plan_routes(warehouses, vehicles, demand_points, hazards=[hazard])
    order_hazard = [s.demand_point_id for s in routes_hazard["veh-1"].stops]
    assert order_hazard == ["dp-B", "dp-A"]
