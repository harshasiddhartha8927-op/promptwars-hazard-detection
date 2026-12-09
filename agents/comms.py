from __future__ import annotations

import asyncio
from typing import Any

from core.decisions import DecisionLog
from core.event_bus import EventBus
from core.state import WorldState


class CommsAgent:
    """Sends template-based notifications for drivers, destinations, and command."""

    def __init__(
        self,
        event_bus: EventBus,
        decision_log: DecisionLog,
        state: WorldState | None = None,
        avg_speed_kmh: float = 30.0,
    ) -> None:
        self.event_bus = event_bus
        self.decision_log = decision_log
        self.state = state
        self.avg_speed_kmh = avg_speed_kmh
        self._notified_route_versions: dict[str, tuple[Any, ...]] = {}

    def _send(self, recipient: str, channel: str, message: str) -> None:
        notification = {
            "recipient": recipient,
            "channel": channel,
            "message": message,
        }
        self.decision_log.log(
            agent="comms",
            inputs={"recipient": recipient, "channel": channel},
            output={"event": "notification.sent", **notification},
            reasoning=message,
        )
        self.event_bus.publish("notification.sent", notification)

    def handle_route_approved(self, payload: dict[str, Any]) -> None:
        vid = str(payload.get("vehicle_id", payload.get("route_id")))
        route = self.state.active_routes.get(vid) if self.state is not None else None

        if route is not None:
            if not route.stops:
                return  # Never send dispatch notifications to vehicles with empty routes

            sig = tuple((s.demand_point_id, tuple(s.waypoints)) for s in route.stops)
            prev_sig = self._notified_route_versions.get(vid)
            if prev_sig == sig:
                return  # At most one dispatch notification per route version
            is_reroute = prev_sig is not None and bool(self.state.hazards)
            self._notified_route_versions[vid] = sig

            dest_id = route.stops[0].demand_point_id
            eta_min = max(
                1,
                round((route.total_distance_m / 1000.0) / self.avg_speed_kmh * 60),
            )
            if is_reroute:
                hazards_str = ", ".join(self.state.hazards.keys())
                driver_msg = (
                    f"Rerouted: original route crosses flood zone {hazards_str}. "
                    f"New destination: {dest_id}."
                )
            else:
                driver_msg = (
                    f"Driver {vid}: your route to {dest_id} has been approved. Proceed."
                )

            self._send(recipient=f"driver:{vid}", channel="radio", message=driver_msg)
            self._send(
                recipient=f"destination:{dest_id}",
                channel="sms",
                message=f"Update for {dest_id}: vehicle {vid} is en route (ETA ~{eta_min} sim min).",
            )
            return

        # Fallback when no WorldState is attached
        self._send(
            recipient=f"driver:{vid}",
            channel="radio",
            message=f"Driver {vid}: your route has been approved. Proceed.",
        )

    def handle_replan_summary(self, payload: dict[str, Any]) -> None:
        changed = payload.get("changed_vehicles", [])
        hazards = payload.get("hazards", [])
        self._send(
            recipient="command",
            channel="dashboard",
            message=f"REPLAN SUMMARY: vehicles {changed} rerouted due to hazards {hazards}.",
        )

    def handle_inventory_low(self, payload: dict[str, Any]) -> None:
        self._send(
            recipient="command",
            channel="dashboard",
            message=(
                f"SHORTFALL: {payload.get('warehouse_id')} {payload.get('item')} "
                f"at {payload.get('remaining')} (below {payload.get('threshold')})."
            ),
        )

    def handle_approval_requested(self, payload: dict[str, Any]) -> None:
        self._send(
            recipient="command",
            channel="dashboard",
            message=(
                f"APPROVAL NEEDED: {payload.get('approval_id')} for "
                f"${payload.get('total_cost_usd')}."
            ),
        )

    def handle_procurement_order(self, payload: dict[str, Any]) -> None:
        self._send(
            recipient="command",
            channel="dashboard",
            message=(
                f"ORDER PLACED: {payload.get('order_id')} for "
                f"{payload.get('quantity')} {payload.get('item')} "
                f"(${payload.get('total_cost_usd')})."
            ),
        )

    async def _listen(self, stream: str, handler: Any) -> None:
        async for payload in self.event_bus.subscribe(stream):
            handler(payload)

    async def run(self) -> None:
        await asyncio.gather(
            self._listen("route.approved", self.handle_route_approved),
            self._listen("replan.summary", self.handle_replan_summary),
            self._listen("inventory.low", self.handle_inventory_low),
            self._listen("approval.requested", self.handle_approval_requested),
            self._listen("procurement.order", self.handle_procurement_order),
        )
