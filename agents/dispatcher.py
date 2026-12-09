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
        self._last_published_sig: dict[str, list[tuple[str, list[tuple[float, float]]]]] | None = None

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

    def _has_stock_for(self, needs: dict[str, float]) -> bool:
        if not self.state.warehouses:
            return False
        total_stock: dict[str, float] = {}
        for wh in self.state.warehouses.values():
            for item, qty in wh.stock.items():
                total_stock[item] = total_stock.get(item, 0.0) + qty
        for item, needed in needs.items():
            if needed > 0 and total_stock.get(item, 0.0) <= 0.0:
                return False
        return True

    def _emit_unserviceable_for_dropped(
        self,
        routes: dict[str, VehicleRoute],
        serviceable_dps: list[Any],
        no_stock_dps: list[Any],
    ) -> None:
        assigned_ids = {
            stop.demand_point_id
            for route in routes.values()
            for stop in route.stops
        }
        max_cap = max(
            (v.capacity_kg for v in self.state.vehicles.values() if v.status != "broken"),
            default=0.0,
        )

        for dp in no_stock_dps:
            reason = f"no stock available for {dp.id} ({dp.needs})"
            self.decision_log.log(
                agent="dispatcher",
                inputs={"demand_point_id": dp.id},
                output={"event": "route.unserviceable", "reason": reason},
                reasoning=reason,
            )
            self.event_bus.publish(
                "route.unserviceable",
                {"route_id": dp.id, "demand_point_id": dp.id, "reason": reason},
            )
            for item, needed in dp.needs.items():
                if needed > 0:
                    self.event_bus.publish(
                        "inventory.low",
                        {
                            "warehouse_id": next(iter(self.state.warehouses), "wh-1"),
                            "item": item,
                            "remaining": 0.0,
                            "threshold": needed,
                            "shortfall": needed,
                        },
                    )

        for dp in serviceable_dps:
            if dp.id in assigned_ids:
                continue
            need_kg = sum(dp.needs.values())
            if need_kg > max_cap:
                reason = f"no capacity: {dp.id} needs {need_kg}kg > max vehicle {max_cap}kg"
            else:
                reason = f"no safe path or insufficient fleet capacity for {dp.id}"
            self.decision_log.log(
                agent="dispatcher",
                inputs={"demand_point_id": dp.id},
                output={"event": "route.unserviceable", "reason": reason},
                reasoning=reason,
            )
            self.event_bus.publish(
                "route.unserviceable",
                {"route_id": dp.id, "demand_point_id": dp.id, "reason": reason},
            )

    def plan_and_publish(self, trigger: str = "startup") -> dict[str, VehicleRoute]:
        unmet_dps = [
            dp for dp in self.state.demand_points.values() if sum(dp.needs.values()) > 0
        ]
        no_stock_dps = [dp for dp in unmet_dps if not self._has_stock_for(dp.needs)]
        serviceable_dps = [dp for dp in unmet_dps if self._has_stock_for(dp.needs)]

        routes = plan_routes(
            warehouses=list(self.state.warehouses.values()),
            vehicles=list(self.state.vehicles.values()),
            demand_points=serviceable_dps,
            hazards=list(self.state.hazards.values()),
        )
        new_sig = {
            vid: [(s.demand_point_id, s.waypoints) for s in r.stops]
            for vid, r in routes.items()
        }
        if self._last_published_sig == new_sig:
            return routes
        self._last_published_sig = new_sig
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

        self._emit_unserviceable_for_dropped(routes, serviceable_dps, no_stock_dps)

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

        previous_routes = dict(self.state.active_routes)
        unmet_dps = [
            dp for dp in self.state.demand_points.values() if sum(dp.needs.values()) > 0
        ]
        no_stock_dps = [dp for dp in unmet_dps if not self._has_stock_for(dp.needs)]
        serviceable_dps = [dp for dp in unmet_dps if self._has_stock_for(dp.needs)]

        routes = plan_routes(
            warehouses=list(self.state.warehouses.values()),
            vehicles=list(self.state.vehicles.values()),
            demand_points=serviceable_dps,
            hazards=list(self.state.hazards.values()),
        )
        new_sig = {
            vid: [(s.demand_point_id, s.waypoints) for s in r.stops]
            for vid, r in routes.items()
        }
        if self._last_published_sig == new_sig:
            return routes
        self._last_published_sig = new_sig
        self.state.active_routes = routes

        self._emit_unserviceable_for_dropped(routes, serviceable_dps, no_stock_dps)

        changed_vehicles: list[str] = []
        for vid, route in routes.items():
            prev = previous_routes.get(vid)
            prev_sig = (
                [(s.demand_point_id, s.waypoints) for s in prev.stops]
                if prev is not None
                else None
            )
            new_sig = [(s.demand_point_id, s.waypoints) for s in route.stops]
            if prev_sig == new_sig:
                continue

            changed_vehicles.append(vid)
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
                    {
                        "route_id": vid,
                        "route": route.model_dump(),
                        "rerouted": True,
                        "hazards": list(self.state.hazards.keys()),
                    },
                )

        if changed_vehicles:
            self.event_bus.publish(
                "replan.summary",
                {
                    "changed_vehicles": changed_vehicles,
                    "hazards": list(self.state.hazards.keys()),
                    "reason": f"Re-planned {changed_vehicles} due to hazards {list(self.state.hazards.keys())}",
                },
            )

        return routes

    async def run(self) -> None:
        await asyncio.sleep(0)
        self.plan_and_publish(trigger="startup")
        async for payload in self.event_bus.subscribe("route.rejected"):
            self.handle_route_rejected(payload)
