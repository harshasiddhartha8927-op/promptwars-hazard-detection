# Autonomous Emergency Response & Supply Chain Logistics Swarm

## Project statement
Develop an AI-powered emergency response and supply chain platform that coordinates essential supply distribution during disasters. The system monitors weather conditions and vehicle locations, identifies available supplies, determines safe delivery routes, and autonomously coordinates relief orders and deliveries through a collaborative network of specialised AI agents.

## MVP scope
- Disaster type: flood
- 3 warehouses, 5 vehicles, 4 demand zones (around Bucharest, Romania)
- Simulated weather/hazard feed (optional: Open-Meteo for real weather)
- Live map dashboard
- Scripted scenario: at T+60s a flood polygon covers a bridge on an active route; the swarm detects it, re-plans, and re-dispatches.

## Golden rules
1. **The LLM never solves routing or allocation math.** Google OR-Tools does. LLMs are used to parse text, explain decisions, draft messages, and choose between qualitative options.
2. Every agent follows: subscribe to events -> read shared state -> decide -> publish events.
3. Every decision is logged to a `decisions` table (agent, inputs, output, reasoning) for explainability.
4. High-stakes actions (e.g., purchases > $10,000) require human approval via `approval.requested`.
5. Graceful degradation: if an external API fails, fall back to cached data / last-known state.
6. All LLM calls go through one wrapper, `core/llm.py`, so the model/provider can be swapped in one place. API keys come from `.env` only.
7. Every slice must ship with tests, and tests must be run before a slice is considered done.
8. Use a fixed random seed in the simulator for reproducible demos.

## Tech stack
- Python 3.11+, FastAPI (+ WebSockets), Pydantic
- Redis Streams (event bus + live cache)
- PostgreSQL + PostGIS (persistent state, geospatial queries)
- OR-Tools (routing / allocation), shapely (polygon checks)
- Agent orchestration: event-bus swarm; LangGraph optional for the dispatcher
- Frontend: React + Leaflet
- Docker Compose for local infrastructure

## Repo structure
```
disaster-swarm/
├── agents/          # one file per agent
├── core/            # models, state, event bus, llm.py
├── optimizer/       # OR-Tools planner
├── simulation/      # synthetic disaster + vehicle movement
├── api/             # FastAPI + websocket
├── dashboard/       # React + Leaflet
├── tests/
├── docker-compose.yml
├── .env.example
└── ARCHITECTURE.md
```

## Shared world state (core/models.py)
```python
from pydantic import BaseModel

class HazardZone(BaseModel):
    id: str
    polygon: list[tuple[float, float]]   # (lat, lon)
    type: str                            # flood, fire, quake...
    severity: int                        # 1-5

class Vehicle(BaseModel):
    id: str
    lat: float
    lon: float
    capacity_kg: float
    load: dict[str, float] = {}
    status: str = "idle"                 # idle, en_route, broken

class Warehouse(BaseModel):
    id: str
    lat: float
    lon: float
    stock: dict[str, float]              # {"water": 5000, "food": 2000}

class DemandPoint(BaseModel):
    id: str
    lat: float
    lon: float
    needs: dict[str, float]
    priority: int                        # hospital=5, shelter=3, ...
```

## Agents
| Agent | Responsibility | Mostly code | LLM used for |
|---|---|---|---|
| Weather & Hazard | Monitor weather/flood feeds, build hazard polygons | Poll API, shapely polygons | Interpreting text alerts/bulletins |
| Fleet Tracking | Vehicle position, capacity, fuel, status | Position updates, breakdown detection | Not needed |
| Inventory | Stock per warehouse/shelter, low-stock alerts | DB queries, thresholds | Not needed |
| Demand | Estimate needs per zone | Population x severity formula | Parsing free-text field reports |
| Route Safety | Validate routes against hazards, trigger re-routes | Polygon intersection (shapely) | Explaining rejections |
| Procurement | Reorder from suppliers on shortfall | Reorder rules | Supplier choice, drafting orders |
| Dispatcher / Orchestrator | Match supply -> demand -> vehicles -> routes | Calls OR-Tools | Conflict resolution, plan explanation |
| Communication | Notify drivers, shelters, command center | Templates | Writing summaries |

## Event streams (Redis)
- `hazard.updated`, `vehicle.position`, `vehicle.status`
- `inventory.low`, `demand.updated`
- `route.proposed`, `route.approved`, `route.rejected`
- `dispatch.assigned`, `procurement.order`
- `approval.requested`, `approval.resolved`
- `notification.sent`

## Core flow
```
hazard.updated -> Route Safety checks active routes
   | unsafe
   v
Dispatcher re-plans (OR-Tools) -> route.proposed
   v
Route Safety validates -> route.approved -> Comms notifies driver
```

## Optimizer notes
- Capacitated VRP with priority-weighted drop penalties (hospitals > shelters > others).
- Distance matrix built from hazard-avoiding routes (OSRM / OpenRouteService with avoid polygons). For the MVP, straight-line distance plus a large penalty for crossing hazard polygons is acceptable.

## Dashboard requirements
- Hazard polygons (red, translucent), moving vehicle markers, planned routes colour-coded (approved / rejected / rerouted)
- Sidebar log of agent decisions with reasoning
- Approval buttons
- KPI strip: coverage %, avg delivery time, stockout rate, routes avoided due to hazards

## Build order (thin slices)
1. Scaffold + docker-compose + models
2. Simulator with scripted flood scenario
3. OR-Tools planner with unit tests
4. Route Safety + Dispatcher end-to-end (1 hazard -> 1 re-route)
5. Inventory, Demand, Procurement, Comms agents
6. FastAPI + WebSocket
7. React/Leaflet dashboard
8. Approval gate, decision log, KPIs, fallback mode demo
