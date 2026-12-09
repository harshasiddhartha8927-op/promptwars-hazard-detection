from __future__ import annotations

import asyncio
from typing import Any

from shapely.geometry import Point, Polygon

from core.decisions import DecisionLog
from core.event_bus import EventBus
from core.state import WorldState


class DemandAgent:
    """Computes needs per demand zone and stores free-text field reports."""

    def __init__(
        self,
        state: WorldState,
        event_bus: EventBus,
        decision_log: DecisionLog,
        zone_populations: dict[str, int] | None = None,
    ) -> None:
        self.state = state
        self.event_bus = event_bus
        self.decision_log = decision_log
        self.zone_populations: dict[str, int] = zone_populations or {
            dp_id: 200 for dp_id in state.demand_points
        }
        self.field_reports: list[dict[str, Any]] = []

    def compute_needs(
        self,
        population: int,
        severity: int,
        near_hazard: bool = False,
    ) -> dict[str, float]:
        multiplier = 1.5 if near_hazard else 1.0
        return {
            "water": round(population * severity * 0.5 * multiplier, 2),
            "food": round(population * severity * 0.25 * multiplier, 2),
            "medical": round(population * severity * 0.125 * multiplier, 2),
        }

    def _is_near_hazard(self, lat: float, lon: float) -> bool:
        pt = Point(lon, lat)
        for hazard in self.state.hazards.values():
            if len(hazard.polygon) >= 3:
                poly = Polygon([(h_lon, h_lat) for h_lat, h_lon in hazard.polygon])
                if poly.buffer(0.01).contains(pt):
                    return True
        return False

    def handle_hazard_updated(self, payload: dict[str, Any]) -> None:
        self.state.apply_hazard_updated(payload)
        severity = int(payload.get("severity", 3))
        for dp_id, dp in self.state.demand_points.items():
            near = self._is_near_hazard(dp.lat, dp.lon)
            if near:
                pop = self.zone_populations.get(dp_id, 200)
                new_needs = self.compute_needs(pop, severity, near_hazard=True)
                dp.needs = new_needs
                event = {
                    "demand_point_id": dp_id,
                    "needs": new_needs,
                    "near_hazard": True,
                }
                self.decision_log.log(
                    agent="demand",
                    inputs={"demand_point_id": dp_id, "population": pop, "severity": severity},
                    output={"event": "demand.updated", **event},
                    reasoning=f"Boosted needs for {dp_id} by 1.5x due to nearby hazard {payload.get('id')}",
                )
                self.event_bus.publish("demand.updated", event)

    def handle_field_report(self, payload: dict[str, Any]) -> None:
        self.field_reports.append(payload)
        self.decision_log.log(
            agent="demand",
            inputs={"field_report": payload},
            output={"stored": True, "total_reports": len(self.field_reports)},
            reasoning="Stored unparsed free-text field.report for future processing",
        )

    async def _listen_hazards(self) -> None:
        async for payload in self.event_bus.subscribe("hazard.updated"):
            self.handle_hazard_updated(payload)

    async def _listen_reports(self) -> None:
        async for payload in self.event_bus.subscribe("field.report"):
            self.handle_field_report(payload)

    async def run(self) -> None:
        await asyncio.gather(self._listen_hazards(), self._listen_reports())
