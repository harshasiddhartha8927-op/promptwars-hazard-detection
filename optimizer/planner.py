from __future__ import annotations

import math
from pydantic import BaseModel, Field
from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from shapely.geometry import LineString, Polygon
from shapely.prepared import PreparedGeometry, prep

from core.models import DemandPoint, HazardZone, Vehicle, Warehouse

HAZARD_LEG_PENALTY_M = 5_000_000
PRIORITY_DROP_PENALTY_BASE = 100_000_000


class RouteStop(BaseModel):
    demand_point_id: str
    lat: float
    lon: float
    delivered: dict[str, float] = Field(default_factory=dict)
    waypoints: list[tuple[float, float]] = Field(default_factory=list)


class VehicleRoute(BaseModel):
    vehicle_id: str
    stops: list[RouteStop] = Field(default_factory=list)
    total_load_kg: float = 0.0
    total_distance_m: int = 0


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """Straight-line distance in meters between two (lat, lon) points."""
    r = 6_371_000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return int(round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))))


def _leg_crosses_hazard(
    p1: tuple[float, float],
    p2: tuple[float, float],
    hazard_polys: list[PreparedGeometry],
) -> bool:
    if not hazard_polys:
        return False
    line = LineString([(p1[1], p1[0]), (p2[1], p2[0])])
    return any(poly.intersects(line) for poly in hazard_polys)


def _find_detour(
    p1: tuple[float, float],
    p2: tuple[float, float],
    raw_polys: list[Polygon],
    prepared_polys: list[PreparedGeometry],
) -> tuple[list[tuple[float, float]], int] | None:
    """Try routing via a buffered convex-hull vertex around intersecting hazard polygons."""
    if not _leg_crosses_hazard(p1, p2, prepared_polys):
        return [], _haversine_m(p1[0], p1[1], p2[0], p2[1])

    best_wp: tuple[float, float] | None = None
    best_dist: int | None = None

    for poly in raw_polys:
        hull = poly.buffer(0.002).convex_hull
        for lon, lat in hull.exterior.coords:
            wp = (round(lat, 6), round(lon, 6))
            if not _leg_crosses_hazard(p1, wp, prepared_polys) and not _leg_crosses_hazard(
                wp, p2, prepared_polys
            ):
                dist = _haversine_m(p1[0], p1[1], wp[0], wp[1]) + _haversine_m(
                    wp[0], wp[1], p2[0], p2[1]
                )
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_wp = wp

    if best_wp is not None and best_dist is not None:
        return [best_wp], best_dist
    return None


def plan_routes(
    warehouses: list[Warehouse],
    vehicles: list[Vehicle],
    demand_points: list[DemandPoint],
    hazards: list[HazardZone],
) -> dict[str, VehicleRoute]:
    """Plan capacitated vehicle routes with priority-weighted drop penalties and hazard avoidance."""
    active_vehicles = [v for v in vehicles if v.status != "broken"]
    routes: dict[str, VehicleRoute] = {
        v.id: VehicleRoute(vehicle_id=v.id) for v in vehicles
    }

    if not active_vehicles or not demand_points:
        return routes

    hazard_polys = [
        Polygon([(lon, lat) for lat, lon in h.polygon])
        for h in hazards
        if len(h.polygon) >= 3
    ]
    prepared_polys = [prep(p) for p in hazard_polys]

    num_vehicles = len(active_vehicles)
    num_demands = len(demand_points)
    dummy_end_node = num_vehicles + num_demands
    num_nodes = dummy_end_node + 1

    coords: list[tuple[float, float]] = (
        [(v.lat, v.lon) for v in active_vehicles]
        + [(dp.lat, dp.lon) for dp in demand_points]
        + [(0.0, 0.0)]
    )

    distance_matrix: list[list[int]] = [[0] * num_nodes for _ in range(num_nodes)]
    detour_waypoints: dict[tuple[int, int], list[tuple[float, float]]] = {}

    for i in range(num_nodes):
        for j in range(num_nodes):
            if i == j or i == dummy_end_node or j == dummy_end_node:
                distance_matrix[i][j] = 0
                continue
            detour = _find_detour(coords[i], coords[j], hazard_polys, prepared_polys)
            if detour is not None:
                wps, dist = detour
                distance_matrix[i][j] = dist
                if wps:
                    detour_waypoints[(i, j)] = wps
            else:
                dist = _haversine_m(coords[i][0], coords[i][1], coords[j][0], coords[j][1])
                distance_matrix[i][j] = dist + HAZARD_LEG_PENALTY_M

    starts = list(range(num_vehicles))
    ends = [dummy_end_node] * num_vehicles
    manager = pywrapcp.RoutingIndexManager(num_nodes, num_vehicles, starts, ends)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index: int, to_index: int) -> int:
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return distance_matrix[from_node][to_node]

    transit_cb_idx = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_cb_idx)

    demands_kg = (
        [0] * num_vehicles
        + [int(round(sum(dp.needs.values()))) for dp in demand_points]
        + [0]
    )

    def demand_callback(from_index: int) -> int:
        from_node = manager.IndexToNode(from_index)
        return demands_kg[from_node]

    demand_cb_idx = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_cb_idx,
        0,
        [int(v.capacity_kg) for v in active_vehicles],
        True,
        "Capacity",
    )

    for dp_idx, dp in enumerate(demand_points):
        node = num_vehicles + dp_idx
        index = manager.NodeToIndex(node)
        penalty = max(1, dp.priority) * PRIORITY_DROP_PENALTY_BASE
        routing.AddDisjunction([index], penalty)

    search_params = pywrapcp.DefaultRoutingSearchParameters()
    search_params.first_solution_strategy = (
        routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    )
    search_params.local_search_metaheuristic = (
        routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    )
    search_params.time_limit.FromSeconds(1)

    solution = routing.SolveWithParameters(search_params)
    if solution is None:
        return routes

    for v_idx, vehicle in enumerate(active_vehicles):
        index = routing.Start(v_idx)
        stops: list[RouteStop] = []
        total_load = 0.0
        total_dist = 0

        while not routing.IsEnd(index):
            next_index = solution.Value(routing.NextVar(index))
            from_node = manager.IndexToNode(index)
            to_node = manager.IndexToNode(next_index)

            if to_node != dummy_end_node and from_node != to_node:
                total_dist += distance_matrix[from_node][to_node]

            if num_vehicles <= to_node < dummy_end_node:
                dp = demand_points[to_node - num_vehicles]
                stops.append(
                    RouteStop(
                        demand_point_id=dp.id,
                        lat=dp.lat,
                        lon=dp.lon,
                        delivered=dict(dp.needs),
                        waypoints=detour_waypoints.get((from_node, to_node), []),
                    )
                )
                total_load += sum(dp.needs.values())

            index = next_index

        routes[vehicle.id] = VehicleRoute(
            vehicle_id=vehicle.id,
            stops=stops,
            total_load_kg=total_load,
            total_distance_m=total_dist,
        )

    return routes
