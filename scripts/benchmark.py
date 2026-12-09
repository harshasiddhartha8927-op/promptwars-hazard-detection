from __future__ import annotations

import logging
import time

from core.models import DemandPoint, Vehicle, Warehouse
from optimizer.planner import plan_routes

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


def benchmark_fleet(num_vehicles: int, num_demands: int = 12) -> float:
    """Measure OR-Tools planning time in milliseconds for a given fleet size."""
    warehouses = [Warehouse(id="wh-1", lat=44.43, lon=26.10, stock={"water": 50000.0})]
    vehicles = [
        Vehicle(
            id=f"veh-{i}",
            lat=44.42 + (i % 5) * 0.01,
            lon=26.06 + (i // 5) * 0.01,
            capacity_kg=1500.0,
        )
        for i in range(num_vehicles)
    ]
    demand_points = [
        DemandPoint(
            id=f"dp-{j}",
            lat=44.41 + (j % 4) * 0.015,
            lon=26.07 + (j // 4) * 0.015,
            needs={"water": 250.0},
            priority=5 if j == 0 else 3,
        )
        for j in range(num_demands)
    ]
    t0 = time.perf_counter()
    plan_routes(warehouses, vehicles, demand_points, hazards=[])
    return round((time.perf_counter() - t0) * 1000.0, 2)


def main() -> None:
    """Run planner benchmarks for 5, 20, and 50 vehicles."""
    for n in (5, 20, 50):
        ms = benchmark_fleet(n)
        logger.info("vehicles=%d -> %.2f ms", n, ms)


if __name__ == "__main__":
    main()
