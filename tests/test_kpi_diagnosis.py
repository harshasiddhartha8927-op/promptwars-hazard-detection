from __future__ import annotations

import math

from core.models import DemandPoint, HazardZone, Vehicle, Warehouse
from core.state import WorldState
from optimizer.planner import plan_routes
from simulation.seed import SimulationWorld
from simulation.simulator import Simulator


def test_detour_route_counted_in_routes_avoided() -> None:
    from api.main import SwarmRuntime

    rt = SwarmRuntime()
    # Simulate a route.proposed with detour waypoints
    rt.rejected_routes.clear()
    rt.routes_avoided_count = 0
    payload = {
        "route_id": "veh-1",
        "route": {
            "vehicle_id": "veh-1",
            "stops": [
                {
                    "demand_point_id": "dp-1",
                    "lat": 44.435,
                    "lon": 26.082,
                    "delivered": {"water": 200.0},
                    "waypoints": [[44.438, 26.073]],
                }
            ],
            "total_load_kg": 200.0,
            "total_distance_m": 3000,
        },
    }
    # A route planned with a detour waypoint because of a hazard should count
    has_detour = any(s.get("waypoints") for s in payload["route"]["stops"])
    assert has_detour is True
    # Verify SwarmRuntime has _count_detour_route helper (fails before fix)
    assert hasattr(rt, "_is_detour_route") and rt._is_detour_route(payload["route"])


def test_measured_delivery_time_within_20_pct_of_eta() -> None:
    # Unobstructed 3.0 km route at 30 km/h -> ETA = 6.0 sim min
    wh = Warehouse(id="wh-1", lat=44.4300, lon=26.0600, stock={"water": 1000.0})
    veh = Vehicle(
        id="veh-1",
        lat=44.4300,
        lon=26.0600,
        capacity_kg=1000.0,
        load={"water": 200.0},
        status="en_route",
    )
    # ~3.0 km east of veh-1
    dp = DemandPoint(
        id="dp-1", lat=44.4300, lon=26.0977, needs={"water": 200.0}, priority=5
    )

    routes = plan_routes([wh], [veh], [dp], hazards=[])
    dist_m = routes["veh-1"].total_distance_m
    eta_min = (dist_m / 1000.0) / 30.0 * 60.0

    world = SimulationWorld(
        warehouses=[wh],
        vehicles=[veh],
        demand_points=[dp],
        vehicle_targets={"veh-1": (dp.lat, dp.lon)},
    )
    state = WorldState(warehouses=[wh], vehicles=[veh], demand_points=[dp])

    sim_time = 0.0
    sim = Simulator(world=world, time_fn=lambda: sim_time)
    while veh.status == "en_route" and sim_time < 3600.0:
        sim.step()
        sim_time += 2.0

    measured_min = sim_time / 60.0
    assert abs(measured_min - eta_min) / eta_min <= 0.20
