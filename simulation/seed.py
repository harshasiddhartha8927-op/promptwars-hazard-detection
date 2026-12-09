from __future__ import annotations

import random
from dataclasses import dataclass

from core.models import DemandPoint, Warehouse, Vehicle

# Bucharest center: 44.4268 N, 26.1025 E
BUCHAREST_LAT = 44.4268
BUCHAREST_LON = 26.1025


@dataclass
class SimulationWorld:
    warehouses: list[Warehouse]
    vehicles: list[Vehicle]
    demand_points: list[DemandPoint]
    vehicle_targets: dict[str, tuple[float, float]]


def _jitter(rng: random.Random, base: float, spread: float = 0.04) -> float:
    return round(base + rng.uniform(-spread, spread), 6)


def create_seed_world(seed: int = 42) -> SimulationWorld:
    """Create reproducible seed data around Bucharest with 3 warehouses, 5 vehicles, 4 demand zones."""
    rng = random.Random(seed)

    warehouses = [
        Warehouse(
            id=f"wh-{i + 1}",
            lat=_jitter(rng, BUCHAREST_LAT, 0.045),
            lon=_jitter(rng, BUCHAREST_LON, 0.055),
            stock={
                "water": float(rng.randint(3000, 6000)),
                "food": float(rng.randint(1500, 3500)),
                "medical": float(rng.randint(500, 1500)),
            },
        )
        for i in range(3)
    ]

    demand_points = [
        DemandPoint(
            id="dp-hospital-1",
            lat=44.4355,
            lon=26.0825,
            needs={"water": 800.0, "food": 400.0, "medical": 500.0},
            priority=5,
        ),
        DemandPoint(
            id="dp-shelter-1",
            lat=_jitter(rng, BUCHAREST_LAT + 0.02, 0.02),
            lon=_jitter(rng, BUCHAREST_LON + 0.02, 0.02),
            needs={"water": 600.0, "food": 500.0, "medical": 150.0},
            priority=3,
        ),
        DemandPoint(
            id="dp-shelter-2",
            lat=_jitter(rng, BUCHAREST_LAT - 0.02, 0.02),
            lon=_jitter(rng, BUCHAREST_LON + 0.015, 0.02),
            needs={"water": 500.0, "food": 450.0, "medical": 100.0},
            priority=3,
        ),
        DemandPoint(
            id="dp-zone-1",
            lat=_jitter(rng, BUCHAREST_LAT - 0.015, 0.02),
            lon=_jitter(rng, BUCHAREST_LON - 0.025, 0.02),
            needs={"water": 400.0, "food": 300.0, "medical": 50.0},
            priority=2,
        ),
    ]

    vehicles: list[Vehicle] = []
    vehicle_targets: dict[str, tuple[float, float]] = {}

    for i in range(5):
        wh = warehouses[i % len(warehouses)]
        dp = demand_points[i % len(demand_points)]
        # Vehicle 1 starts west of Dambovita bridge and heads east toward dp-hospital-1
        if i == 0:
            lat, lon = 44.4320, 26.0600
            target = (dp.lat, dp.lon)
        else:
            lat, lon = wh.lat, wh.lon
            target = (dp.lat, dp.lon)

        vid = f"veh-{i + 1}"
        vehicles.append(
            Vehicle(
                id=vid,
                lat=lat,
                lon=lon,
                capacity_kg=float(rng.choice([1000, 1500, 2000])),
                load={"water": 200.0, "food": 100.0, "medical": 100.0},
                status="en_route",
            )
        )
        vehicle_targets[vid] = target

    return SimulationWorld(
        warehouses=warehouses,
        vehicles=vehicles,
        demand_points=demand_points,
        vehicle_targets=vehicle_targets,
    )
