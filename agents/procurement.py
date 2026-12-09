from __future__ import annotations

import asyncio
from typing import Any

from core.decisions import DecisionLog
from core.event_bus import EventBus
from core.state import WorldState

UNIT_PRICES_USD: dict[str, float] = {
    "water": 2.0,
    "food": 5.0,
    "medical": 25.0,
}


class ProcurementAgent:
    """Creates procurement orders on shortfall, gating high-value orders behind approval."""

    def __init__(
        self,
        state: WorldState,
        event_bus: EventBus,
        decision_log: DecisionLog,
        approval_threshold_usd: float = 10_000.0,
        reorder_qty: float = 6_000.0,
    ) -> None:
        self.state = state
        self.event_bus = event_bus
        self.decision_log = decision_log
        self.approval_threshold_usd = approval_threshold_usd
        self.reorder_qty = reorder_qty
        self.pending_approvals: dict[str, dict[str, Any]] = {}
        self._ordered_keys: set[tuple[str, str]] = set()

    def handle_inventory_low(self, payload: dict[str, Any]) -> None:
        wh_id = str(payload.get("warehouse_id", "wh-1"))
        item = str(payload.get("item", "water"))
        if (wh_id, item) in self._ordered_keys:
            return
        self._ordered_keys.add((wh_id, item))

        qty = max(self.reorder_qty, float(payload.get("shortfall", 0.0)))
        unit_price = UNIT_PRICES_USD.get(item, 5.0)
        total_cost = round(qty * unit_price, 2)

        order = {
            "order_id": f"po-{wh_id}-{item}",
            "warehouse_id": wh_id,
            "item": item,
            "quantity": qty,
            "total_cost_usd": total_cost,
        }

        if total_cost > self.approval_threshold_usd:
            approval_id = f"apr-{wh_id}-{item}"
            self.pending_approvals[approval_id] = order
            req = {
                "approval_id": approval_id,
                "order": order,
                "total_cost_usd": total_cost,
                "threshold_usd": self.approval_threshold_usd,
                "reason": f"Order {order['order_id']} (${total_cost}) exceeds ${self.approval_threshold_usd} threshold",
            }
            self.decision_log.log(
                agent="procurement",
                inputs={"trigger": "inventory.low", **payload},
                output={"event": "approval.requested", **req},
                reasoning=req["reason"],
            )
            self.event_bus.publish("approval.requested", req)
        else:
            self.decision_log.log(
                agent="procurement",
                inputs={"trigger": "inventory.low", **payload},
                output={"event": "procurement.order", **order},
                reasoning=f"Placed order {order['order_id']} (${total_cost}) within auto-approval limit",
            )
            self.event_bus.publish("procurement.order", order)

    def handle_approval_resolved(self, payload: dict[str, Any]) -> None:
        approval_id = str(payload.get("approval_id", ""))
        order = self.pending_approvals.pop(approval_id, None)
        if order is None:
            return

        if payload.get("approved", False):
            self.decision_log.log(
                agent="procurement",
                inputs={"approval_id": approval_id, "approved": True},
                output={"event": "procurement.order", **order},
                reasoning=f"Approval {approval_id} granted; placing order {order['order_id']}",
            )
            self.event_bus.publish("procurement.order", order)
        else:
            reason = f"Approval {approval_id} denied; order {order['order_id']} cancelled"
            self.decision_log.log(
                agent="procurement",
                inputs={"approval_id": approval_id, "approved": False},
                output={"status": "cancelled", "order_id": order["order_id"]},
                reasoning=reason,
            )
            self.event_bus.publish(
                "shortfall.unresolved",
                {
                    "warehouse_id": order["warehouse_id"],
                    "item": order["item"],
                    "order_id": order["order_id"],
                    "reason": reason,
                },
            )

    async def _listen_inventory_low(self) -> None:
        async for payload in self.event_bus.subscribe("inventory.low"):
            self.handle_inventory_low(payload)

    async def _listen_approval_resolved(self) -> None:
        async for payload in self.event_bus.subscribe("approval.resolved"):
            self.handle_approval_resolved(payload)

    async def run(self) -> None:
        await asyncio.gather(
            self._listen_inventory_low(),
            self._listen_approval_resolved(),
        )
