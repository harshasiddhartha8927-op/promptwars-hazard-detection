from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from agents.comms import CommsAgent
from agents.demand import DemandAgent
from agents.dispatcher import DispatcherAgent
from agents.inventory import InventoryAgent
from agents.procurement import ProcurementAgent
from agents.route_safety import RouteSafetyAgent
from core.decisions import DecisionLog
from core.event_bus import InMemoryEventBus
from core.state import WorldState
from simulation.seed import create_seed_world
from simulation.simulator import Simulator

ALL_STREAMS = [
    "hazard.updated",
    "vehicle.position",
    "route.proposed",
    "route.approved",
    "route.rejected",
    "route.unserviceable",
    "replan.summary",
    "inventory.low",
    "demand.updated",
    "approval.requested",
    "approval.resolved",
    "procurement.order",
    "notification.sent",
    "delivery.completed",
]


class SwarmRuntime:
    def __init__(self) -> None:
        self.bus = InMemoryEventBus()
        self.seed = int(os.getenv("SIMULATION_SEED", "42"))
        self.sim_speed = float(os.getenv("SIM_SPEED", "5.0"))
        self.world = create_seed_world(seed=self.seed)
        self.state = WorldState(
            warehouses=self.world.warehouses,
            vehicles=self.world.vehicles,
            demand_points=self.world.demand_points,
        )
        self.decision_log = DecisionLog()
        self.route_safety = RouteSafetyAgent(self.state, self.bus, self.decision_log)
        self.dispatcher = DispatcherAgent(self.state, self.bus, self.decision_log)
        self.inventory = InventoryAgent(self.state, self.bus, self.decision_log)
        self.demand = DemandAgent(self.state, self.bus, self.decision_log)
        self.procurement = ProcurementAgent(self.state, self.bus, self.decision_log)
        self.comms = CommsAgent(self.bus, self.decision_log, state=self.state)
        self.simulator = Simulator(
            world=self.world,
            event_bus=self.bus,
            tick_interval=2.0 / max(self.sim_speed, 0.1),
            hazard_trigger_seconds=60.0 / max(self.sim_speed, 0.1),
        )
        self.ws_clients: set[WebSocket] = set()
        self.tasks: list[asyncio.Task[Any]] = []
        self.routes_avoided_count = 0
        self.stockout_count = 0

    def state_snapshot(self) -> dict[str, Any]:
        return {
            "hazards": [h.model_dump() for h in self.state.hazards.values()],
            "vehicles": [v.model_dump() for v in self.state.vehicles.values()],
            "warehouses": [w.model_dump() for w in self.state.warehouses.values()],
            "demand_points": [
                {
                    **dp.model_dump(),
                    "delivered": self.state.delivered_per_dp.get(dp.id, {}),
                }
                for dp in self.state.demand_points.values()
            ],
            "routes": {
                vid: r.model_dump() for vid, r in self.state.active_routes.items()
            },
            "pending_approvals": [
                {"approval_id": k, **v}
                for k, v in self.procurement.pending_approvals.items()
            ],
        }

    def kpis(self) -> dict[str, Any]:
        total_initial = sum(
            qty
            for needs in self.state.initial_needs.values()
            for qty in needs.values()
        )
        total_delivered = sum(
            qty
            for delivered in self.state.delivered_per_dp.values()
            for qty in delivered.values()
        )
        coverage_pct = round(
            (total_delivered / total_initial * 100.0) if total_initial else 100.0, 1
        )

        times = self.state.delivery_times_min
        avg_delivery_time_min = round(sum(times) / len(times), 2) if times else 0.0

        # stockout_count: number of times a warehouse item fell below low_threshold (inventory.low)
        return {
            "coverage_pct": coverage_pct,
            "avg_delivery_time_min": avg_delivery_time_min,
            "stockout_count": self.stockout_count,
            "routes_avoided_due_to_hazards": self.routes_avoided_count,
        }

    async def _broadcast_stream(self, stream: str) -> None:
        async for payload in self.bus.subscribe(stream):
            if stream == "route.rejected":
                self.routes_avoided_count += 1
            elif stream == "inventory.low":
                self.stockout_count += 1
            elif stream == "delivery.completed":
                delivered = self.state.apply_delivery_completed(payload)
                self.decision_log.log(
                    agent="simulator",
                    inputs={"vehicle_id": payload.get("vehicle_id"), "demand_point_id": payload.get("demand_point_id")},
                    output={"event": "delivery.completed", "delivered": delivered},
                    reasoning=f"Vehicle {payload.get('vehicle_id')} delivered {delivered} to {payload.get('demand_point_id')}",
                )
            msg = {
                "stream": stream,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": payload,
            }
            dead: list[WebSocket] = []
            for ws in list(self.ws_clients):
                try:
                    await ws.send_json(msg)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self.ws_clients.discard(ws)

    async def _sim_loop(self) -> None:
        while True:
            self.simulator.step()
            await asyncio.sleep(self.simulator.tick_interval)

    def start(self) -> None:
        self.tasks = [
            asyncio.create_task(self.state.run(self.bus)),
            asyncio.create_task(self.route_safety.run()),
            asyncio.create_task(self.dispatcher.run()),
            asyncio.create_task(self.inventory.run()),
            asyncio.create_task(self.demand.run()),
            asyncio.create_task(self.procurement.run()),
            asyncio.create_task(self.comms.run()),
            asyncio.create_task(self._sim_loop()),
            *[asyncio.create_task(self._broadcast_stream(s)) for s in ALL_STREAMS],
        ]

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()


runtime = SwarmRuntime()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    runtime.start()
    yield
    await runtime.stop()


app = FastAPI(title="Disaster Swarm API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/state")
def get_state() -> dict[str, Any]:
    return runtime.state_snapshot()


@app.get("/decisions")
def get_decisions() -> list[dict[str, Any]]:
    return [r.model_dump() for r in runtime.decision_log.records]


@app.get("/kpis")
def get_kpis() -> dict[str, Any]:
    return runtime.kpis()


@app.post("/scenario/reset")
async def reset_scenario() -> dict[str, str]:
    global runtime
    ws_clients = set(runtime.ws_clients)
    await runtime.stop()
    runtime = SwarmRuntime()
    runtime.ws_clients = ws_clients
    runtime.start()
    return {"status": "reset"}


@app.post("/scenario/trigger-hazard")
def trigger_hazard() -> dict[str, Any]:
    hazard = runtime.simulator._build_bridge_flood_hazard()
    runtime.simulator.hazard_triggered = True
    runtime.simulator.active_hazards.append(hazard)
    runtime.bus.publish("hazard.updated", hazard.model_dump())
    return {"status": "triggered", "hazard_id": hazard.id}


@app.post("/approvals/{approval_id}/approve")
def approve_request(approval_id: str) -> dict[str, Any]:
    runtime.bus.publish(
        "approval.resolved", {"approval_id": approval_id, "approved": True}
    )
    return {"approval_id": approval_id, "approved": True}


@app.post("/approvals/{approval_id}/reject")
def reject_request(approval_id: str) -> dict[str, Any]:
    runtime.bus.publish(
        "approval.resolved", {"approval_id": approval_id, "approved": False}
    )
    return {"approval_id": approval_id, "approved": False}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket.accept()
    runtime.ws_clients.add(websocket)
    try:
        await websocket.send_json(
            {
                "stream": "state.snapshot",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": runtime.state_snapshot(),
            }
        )
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        runtime.ws_clients.discard(websocket)
