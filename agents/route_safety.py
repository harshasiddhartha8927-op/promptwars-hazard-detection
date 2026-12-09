from __future__ import annotations

import asyncio
from typing import Any

from shapely.geometry import LineString, Polygon

from core.decisions import DecisionLog
from core.event_bus import EventBus
from core.llm import LLMClient
from core.models import HazardZone
from core.state import WorldState
from optimizer.planner import VehicleRoute


class RouteSafetyAgent:
    """Validates active and proposed routes against hazard polygons using Shapely."""

    def __init__(
        self,
        state: WorldState,
        event_bus: EventBus,
        decision_log: DecisionLog,
        llm: LLMClient | None = None,
    ) -> None:
        self.state = state
        self.event_bus = event_bus
        self.decision_log = decision_log
        self.llm = llm

    def check_route(
        self,
        route: VehicleRoute,
        hazards: list[HazardZone],
    ) -> tuple[bool, str | None, str]:
        if not route.stops or not hazards:
            return (
                True,
                None,
                f"Route {route.vehicle_id} is clear of all {len(hazards)} active hazards",
            )

        vehicle = self.state.vehicles.get(route.vehicle_id)
        points: list[tuple[float, float]] = []
        if vehicle is not None:
            points.append((vehicle.lat, vehicle.lon))
        for s in route.stops:
            points.extend(s.waypoints)
            points.append((s.lat, s.lon))

        hazard_polys = [
            (h, Polygon([(lon, lat) for lat, lon in h.polygon]))
            for h in hazards
            if len(h.polygon) >= 3
        ]

        for idx in range(len(points) - 1):
            p1, p2 = points[idx], points[idx + 1]
            leg = LineString([(p1[1], p1[0]), (p2[1], p2[0])])
            for hazard, poly in hazard_polys:
                if leg.intersects(poly):
                    reason = (
                        f"Route {route.vehicle_id} leg {idx} ({p1}->{p2}) "
                        f"intersects {hazard.type} hazard {hazard.id}"
                    )
                    return False, hazard.id, reason

        return (
            True,
            None,
            f"Route {route.vehicle_id} is clear of all {len(hazards)} active hazards",
        )

    def _validate_and_publish(self, route: VehicleRoute, trigger: str) -> None:
        hazards = list(self.state.hazards.values())
        is_safe, hazard_id, reason = self.check_route(route, hazards)

        if is_safe:
            output = {
                "route_id": route.vehicle_id,
                "vehicle_id": route.vehicle_id,
                "reason": reason,
            }
            self.decision_log.log(
                agent="route_safety",
                inputs={"trigger": trigger, "route_id": route.vehicle_id, "hazards": [h.id for h in hazards]},
                output={"status": "approved", **output},
                reasoning=reason,
            )
            self.event_bus.publish("route.approved", output)
        else:
            output = {
                "route_id": route.vehicle_id,
                "vehicle_id": route.vehicle_id,
                "hazard_id": hazard_id,
                "reason": reason,
            }
            self.decision_log.log(
                agent="route_safety",
                inputs={"trigger": trigger, "route_id": route.vehicle_id, "hazards": [h.id for h in hazards]},
                output={"status": "rejected", **output},
                reasoning=reason,
            )
            self.event_bus.publish("route.rejected", output)
            if self.llm is not None:
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(self._explain_rejection(output))
                except RuntimeError:
                    pass

    async def _explain_rejection(self, rejected_event: dict[str, Any]) -> None:
        prompt = (
            f"Route: {rejected_event['route_id']}, Hazard: {rejected_event['hazard_id']}, "
            f"Reason: {rejected_event['reason']}. "
            "Write a 1-2 sentence plain-language explanation for the driver and command."
        )
        text = await self.llm.complete(
            prompt,
            fast=True,
            system="Use only facts from the event. Do not invent locations or actions.",
        )
        explanation = text or rejected_event["reason"]
        payload = {"route_id": rejected_event["route_id"], "explanation": explanation}
        self.decision_log.log(
            agent="route_safety",
            inputs={"route_id": rejected_event["route_id"]},
            output={"event": "route.explanation", **payload},
            reasoning=explanation,
        )
        self.event_bus.publish("route.explanation", payload)

    def handle_hazard_updated(self, payload: dict[str, Any]) -> None:
        self.state.apply_hazard_updated(payload)
        for route in list(self.state.active_routes.values()):
            self._validate_and_publish(route, trigger="hazard.updated")

    def handle_route_proposed(self, payload: dict[str, Any]) -> None:
        route = self.state.apply_route_proposed(payload)
        self._validate_and_publish(route, trigger="route.proposed")

    async def _listen_hazards(self) -> None:
        async for payload in self.event_bus.subscribe("hazard.updated"):
            self.handle_hazard_updated(payload)

    async def _listen_proposed(self) -> None:
        async for payload in self.event_bus.subscribe("route.proposed"):
            self.handle_route_proposed(payload)

    async def run(self) -> None:
        await asyncio.gather(self._listen_hazards(), self._listen_proposed())
