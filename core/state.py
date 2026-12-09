from __future__ import annotations

import asyncio
from typing import Any

from core.event_bus import EventBus
from core.models import DemandPoint, HazardZone, Vehicle, Warehouse
from optimizer.planner import VehicleRoute


class WorldState:
    """Shared world state updated from EventBus streams."""

    def __init__(
        self,
        warehouses: list[Warehouse] | None = None,
        vehicles: list[Vehicle] | None = None,
        demand_points: list[DemandPoint] | None = None,
        hazards: list[HazardZone] | None = None,
        active_routes: dict[str, VehicleRoute] | None = None,
    ) -> None:
        self.warehouses: dict[str, Warehouse] = {w.id: w for w in (warehouses or [])}
        self.vehicles: dict[str, Vehicle] = {v.id: v for v in (vehicles or [])}
        self.demand_points: dict[str, DemandPoint] = {
            dp.id: dp for dp in (demand_points or [])
        }
        self.hazards: dict[str, HazardZone] = {h.id: h for h in (hazards or [])}
        self.active_routes: dict[str, VehicleRoute] = dict(active_routes or {})
        self.initial_needs: dict[str, dict[str, float]] = {
            dp.id: dict(dp.needs) for dp in (demand_points or [])
        }
        self.delivered_per_dp: dict[str, dict[str, float]] = {
            dp.id: {} for dp in (demand_points or [])
        }
        self.dispatch_times: dict[str, float] = {}
        self.delivery_times_min: list[float] = []

    def apply_hazard_updated(self, payload: dict[str, Any]) -> HazardZone:
        hazard = HazardZone.model_validate(payload)
        self.hazards[hazard.id] = hazard
        return hazard

    def apply_vehicle_position(self, payload: dict[str, Any]) -> None:
        vid = payload["vehicle_id"]
        if vid in self.vehicles:
            self.vehicles[vid].lat = float(payload["lat"])
            self.vehicles[vid].lon = float(payload["lon"])
            if "status" in payload:
                self.vehicles[vid].status = str(payload["status"])

    def apply_route_proposed(self, payload: dict[str, Any]) -> VehicleRoute:
        route = VehicleRoute.model_validate(payload["route"])
        self.active_routes[route.vehicle_id] = route
        return route

    def apply_delivery_completed(self, payload: dict[str, Any]) -> dict[str, float]:
        vid = str(payload["vehicle_id"])
        dp_id = str(payload["demand_point_id"])
        requested: dict[str, float] = payload.get("quantities", {})
        delivered: dict[str, float] = {}

        vehicle = self.vehicles.get(vid)
        dp = self.demand_points.get(dp_id)

        for item, qty in requested.items():
            carry = vehicle.load.get(item, 0.0) if vehicle is not None else float(qty)
            remaining_need = dp.needs.get(item, 0.0) if dp is not None else float(qty)
            actual = min(carry, float(qty), remaining_need)
            if actual <= 0:
                continue
            delivered[item] = actual
            if vehicle is not None:
                vehicle.load[item] = max(0.0, carry - actual)
            if dp is not None:
                dp.needs[item] = max(0.0, dp.needs.get(item, 0.0) - actual)
            self.delivered_per_dp.setdefault(dp_id, {})
            self.delivered_per_dp[dp_id][item] = (
                self.delivered_per_dp[dp_id].get(item, 0.0) + actual
            )

        elapsed_s = float(payload.get("elapsed_s", 0.0))
        dispatch_s = self.dispatch_times.get(vid, 0.0)
        self.delivery_times_min.append(max(0.1, round((elapsed_s - dispatch_s) / 60.0, 2)))
        self.active_routes.pop(vid, None)
        return delivered

    async def _listen_hazards(self, event_bus: EventBus) -> None:
        async for payload in event_bus.subscribe("hazard.updated"):
            self.apply_hazard_updated(payload)

    async def _listen_positions(self, event_bus: EventBus) -> None:
        async for payload in event_bus.subscribe("vehicle.position"):
            self.apply_vehicle_position(payload)

    async def _listen_routes(self, event_bus: EventBus) -> None:
        async for payload in event_bus.subscribe("route.proposed"):
            self.apply_route_proposed(payload)

    async def run(self, event_bus: EventBus) -> None:
        await asyncio.gather(
            self._listen_hazards(event_bus),
            self._listen_positions(event_bus),
            self._listen_routes(event_bus),
        )
