from __future__ import annotations

from typing import Any

from core.decisions import DecisionLog
from core.event_bus import EventBus
from core.state import WorldState


class InventoryAgent:
    """Tracks warehouse stock, deducts on dispatch, and publishes inventory.low."""

    def __init__(
        self,
        state: WorldState,
        event_bus: EventBus,
        decision_log: DecisionLog,
        low_threshold: float = 500.0,
    ) -> None:
        self.state = state
        self.event_bus = event_bus
        self.decision_log = decision_log
        self.low_threshold = low_threshold
        self._low_alerted: set[tuple[str, str]] = set()

    def handle_dispatch_assigned(self, payload: dict[str, Any]) -> None:
        wh_id = payload.get("warehouse_id")
        items: dict[str, float] = payload.get("items", {})
        if not wh_id or wh_id not in self.state.warehouses:
            if not self.state.warehouses:
                return
            wh_id = next(iter(self.state.warehouses))

        warehouse = self.state.warehouses[wh_id]
        for item, qty in items.items():
            current = warehouse.stock.get(item, 0.0)
            new_qty = max(0.0, current - float(qty))
            warehouse.stock[item] = new_qty

            if new_qty < self.low_threshold and (wh_id, item) not in self._low_alerted:
                self._low_alerted.add((wh_id, item))
                shortfall = self.low_threshold - new_qty
                alert = {
                    "warehouse_id": wh_id,
                    "item": item,
                    "remaining": new_qty,
                    "threshold": self.low_threshold,
                    "shortfall": shortfall,
                }
                self.decision_log.log(
                    agent="inventory",
                    inputs={"warehouse_id": wh_id, "item": item, "deducted": qty},
                    output={"event": "inventory.low", **alert},
                    reasoning=f"{wh_id} {item} stock ({new_qty}) fell below threshold ({self.low_threshold})",
                )
                self.event_bus.publish("inventory.low", alert)

    def handle_inventory_received(self, payload: dict[str, Any]) -> None:
        wh_id = str(payload.get("warehouse_id", ""))
        item = str(payload.get("item", ""))
        qty = float(payload.get("quantity", 0.0))
        if wh_id in self.state.warehouses and qty > 0:
            wh = self.state.warehouses[wh_id]
            wh.stock[item] = wh.stock.get(item, 0.0) + qty
            if wh.stock[item] >= self.low_threshold:
                self._low_alerted.discard((wh_id, item))
            self.decision_log.log(
                agent="inventory",
                inputs={"warehouse_id": wh_id, "item": item, "quantity": qty},
                output={"event": "inventory.received", "new_stock": wh.stock[item]},
                reasoning=f"Received {qty} {item} at {wh_id}; stock is now {wh.stock[item]}",
            )

    async def run(self) -> None:
        async for payload in self.event_bus.subscribe("dispatch.assigned"):
            self.handle_dispatch_assigned(payload)
