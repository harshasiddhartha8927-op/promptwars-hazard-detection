from __future__ import annotations

import asyncio
from typing import Any

from shapely.geometry import LineString, Polygon

from core.decisions import DecisionLog
from core.event_bus import EventBus
from core.state import WorldState
from optimizer.planner import VehicleRoute, plan_routes


class DispatcherAgent:
    """Plans routes using OR-Tools on startup and re-plans across all vehicles on route.rejected."""

    def __init__(
        self,
        state: WorldState,
        event_bus: EventBus,
        decision_log: DecisionLog,
    ) -> None:
        self.state = state
        self.event_bus = event_bus
        self.decision_log = decision_log
        self._last_replanned_hazards: frozenset[str] | None = None

    def _route_crosses_hazards(self, route: VehicleRoute) -> bool:
        if not route.stops or not self.state.hazards:
            return False
        vehicle = self.state.vehicles.get(route.vehicle_id)
        points: list[tuple[float, float]] = []
        if vehicle is not None:
            points.append((vehicle.lat, vehicle.lon))
        for s in route.stops:
            points.extend(s.waypoints)
            points.append((s.lat, s.lon))

        polys = [
            Polygon([(lon, lat) for lat, lon in h.polygon])
            for h in self.state.hazards.values()
            if len(h.polygon) >= 3
        ]
        for idx in range(len(points) - 1):
            leg = LineString(
                [(points[idx][1], points[idx][0]), (points[idx + 1][1], points[idx + 1][0])]
            )
            if any(leg.intersects(poly) for poly in polys):
                return True
        return False

    def plan_and_publish(self, trigger: str = "startup") -> dict[str, VehicleRoute]:
        routes = plan_routes(
            warehouses=list(self.state.warehouses.values()),
            vehicles=list(self.state.vehicles.values()),
            demand_points=list(self.state.demand_points.values()),
            hazards=list(self.state.hazards.values()),
        )
        self.state.active_routes = routes

        # Note: When there are more vehicles than demand points (e.g. 5 vehicles, 4 demand points),
        # surplus vehicles (such as veh-3) receive an empty route (stops=[]).
        reasoning = (
            f"Planned {len(routes)} vehicle routes via OR-Tools "
            f"(trigger={trigger}, hazards={list(self.state.hazards.keys())})"
        )
        self.decision_log.log(
            agent="dispatcher",
            inputs={
                "trigger": trigger,
                "vehicles": list(self.state.vehicles.keys()),
                "hazards": list(self.state.hazards.keys()),
            },
            output={
                "routes": {
                    vid: [s.demand_point_id for s in r.stops]
                    for vid, r in routes.items()
                }
            },
            reasoning=reasoning,
        )

        for vid, route in routes.items():
            if self._route_crosses_hazards(route):
                reason = (
                    f"No safe route or detour exists for {vid} avoiding active hazards "
                    f"{list(self.state.hazards.keys())}"
                )
                self.event_bus.publish(
                    "route.unserviceable",
                    {"route_id": vid, "vehicle_id": vid, "reason": reason},
                )
            else:
                self.event_bus.publish(
                    "route.proposed",
                    {"route_id": vid, "route": route.model_dump()},
                )

        return routes

    def handle_route_rejected(self, payload: dict[str, Any]) -> dict[str, VehicleRoute]:
        current_hazards = frozenset(self.state.hazards.keys())
        if self._last_replanned_hazards == current_hazards:
            return self.state.active_routes
        self._last_replanned_hazards = current_hazards
        return self.plan_and_publish(
            trigger=f"route.rejected:{payload.get('route_id')}"
        )

    async def run(self) -> None:
        await asyncio.sleep(0)
        self.plan_and_publish(trigger="startup")
        async for payload in self.event_bus.subscribe("route.rejected"):
            self.handle_route_rejected(payload)
