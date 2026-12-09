from __future__ import annotations

import math
import time
from typing import Any, Callable

from core.event_bus import EventBus
from core.models import HazardZone, Vehicle
from simulation.seed import SimulationWorld, create_seed_world


def _haversine_step(
    lat: float,
    lon: float,
    target_lat: float,
    target_lon: float,
    step_m: float,
) -> tuple[float, float, bool]:
    """Move (lat, lon) toward (target_lat, target_lon) by up to step_m meters."""
    m_per_deg_lat = 111_195.0
    m_per_deg_lon = 111_195.0 * math.cos(math.radians(lat))
    dlat_m = (target_lat - lat) * m_per_deg_lat
    dlon_m = (target_lon - lon) * m_per_deg_lon
    dist_m = math.hypot(dlat_m, dlon_m)
    if dist_m <= step_m or dist_m == 0.0:
        return target_lat, target_lon, True
    ratio = step_m / dist_m
    new_lat = round(lat + (dlat_m * ratio) / m_per_deg_lat, 6)
    new_lon = round(lon + (dlon_m * ratio) / m_per_deg_lon, 6)
    return new_lat, new_lon, False


class Simulator:
    """Moves vehicles every tick and triggers a scripted flood hazard at T+60s."""

    def __init__(
        self,
        world: SimulationWorld | None = None,
        event_bus: EventBus | None = None,
        time_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        tick_interval: float = 2.0,
        hazard_trigger_seconds: float = 60.0,
        speed_kmh: float = 30.0,
        sim_tick_seconds: float = 2.0,
        step_deg: float | None = None,
    ) -> None:
        self.world = world or create_seed_world()
        self.event_bus = event_bus
        self.time_fn = time_fn
        self.sleep_fn = sleep_fn
        self.tick_interval = tick_interval
        self.hazard_trigger_seconds = hazard_trigger_seconds
        self.speed_kmh = speed_kmh
        self.sim_tick_seconds = sim_tick_seconds
        if step_deg is not None:
            self.step_m = step_deg * 111_195.0
        else:
            self.step_m = (speed_kmh * 1000.0 / 3600.0) * sim_tick_seconds

        self.start_time: float | None = None
        self.hazard_triggered = False
        self.active_hazards: list[HazardZone] = []

    def _target_dp_id(self, target: tuple[float, float]) -> str:
        for dp in self.world.demand_points:
            if (dp.lat, dp.lon) == target:
                return dp.id
        return "unknown"

    def _publish(self, stream: str, payload: dict[str, Any]) -> None:
        if self.event_bus is not None:
            self.event_bus.publish(stream, payload)

    def _build_bridge_flood_hazard(self) -> HazardZone:
        """Flood polygon covering the Dambovita bridge on veh-1's active route."""
        return HazardZone(
            id="hazard-flood-bridge-1",
            polygon=[
                (44.4330, 26.0700),
                (44.4330, 26.0760),
                (44.4365, 26.0760),
                (44.4365, 26.0700),
            ],
            type="flood",
            severity=4,
        )

    def step(self) -> dict[str, Any]:
        """Advance one simulation tick: move vehicles and check scripted hazard."""
        now = self.time_fn()
        if self.start_time is None:
            self.start_time = now

        elapsed = now - self.start_time
        moved_vehicles: list[Vehicle] = []

        for vehicle in self.world.vehicles:
            if vehicle.status != "en_route":
                continue
            target = self.world.vehicle_targets.get(vehicle.id)
            if target is None:
                continue

            new_lat, new_lon, arrived = _haversine_step(
                vehicle.lat, vehicle.lon, target[0], target[1], self.step_m
            )
            vehicle.lat = new_lat
            vehicle.lon = new_lon
            if arrived:
                vehicle.status = "idle"
                if any(qty > 0 for qty in vehicle.load.values()):
                    self._publish(
                        "delivery.completed",
                        {
                            "vehicle_id": vehicle.id,
                            "demand_point_id": self._target_dp_id(target),
                            "quantities": dict(vehicle.load),
                            "elapsed_s": round(elapsed, 2),
                        },
                    )

            moved_vehicles.append(vehicle)
            self._publish(
                "vehicle.position",
                {
                    "vehicle_id": vehicle.id,
                    "lat": vehicle.lat,
                    "lon": vehicle.lon,
                    "status": vehicle.status,
                    "elapsed_s": round(elapsed, 2),
                },
            )

        hazard_event: HazardZone | None = None
        if not self.hazard_triggered and elapsed >= self.hazard_trigger_seconds:
            self.hazard_triggered = True
            hazard_event = self._build_bridge_flood_hazard()
            self.active_hazards.append(hazard_event)
            self._publish("hazard.updated", hazard_event.model_dump())

        return {
            "elapsed": elapsed,
            "moved_vehicles": len(moved_vehicles),
            "hazard_triggered": hazard_event is not None,
        }

    def run(self, max_ticks: int | None = None) -> None:
        """Run the simulation loop until interrupted or max_ticks is reached."""
        ticks = 0
        while max_ticks is None or ticks < max_ticks:
            self.step()
            ticks += 1
            if max_ticks is not None and ticks >= max_ticks:
                break
            self.sleep_fn(self.tick_interval)
