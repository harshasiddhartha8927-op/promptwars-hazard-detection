from __future__ import annotations

import argparse
import os

from typing import Any, AsyncIterator

from dotenv import load_dotenv

from core.event_bus import EventBus, get_event_bus
from simulation.seed import create_seed_world
from simulation.simulator import Simulator


class VerboseEventBus(EventBus):
    """Wraps an EventBus to log every published event to stdout."""

    def __init__(self, inner: EventBus) -> None:
        self._inner = inner

    def publish(self, stream: str, payload: dict[str, Any]) -> None:
        if stream == "hazard.updated":
            print(
                f"HAZARD FIRED: [{stream}] id={payload.get('id')} "
                f"type={payload.get('type')} severity={payload.get('severity')}"
            )
        elif stream == "vehicle.position":
            print(
                f"[{stream}] vehicle_id={payload.get('vehicle_id')} "
                f"pos=({payload.get('lat')}, {payload.get('lon')}) "
                f"status={payload.get('status')}"
            )
        else:
            print(f"[{stream}] {payload}")
        self._inner.publish(stream, payload)

    async def subscribe(self, stream: str) -> AsyncIterator[dict[str, Any]]:
        async for event in self._inner.subscribe(stream):
            yield event


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Run the Disaster Swarm simulator.")
    parser.add_argument(
        "--seed",
        type=int,
        default=int(os.getenv("SIMULATION_SEED", "42")),
        help="Random seed for reproducible world generation.",
    )
    parser.add_argument(
        "--tick-interval",
        type=float,
        default=2.0,
        help="Seconds between simulation ticks.",
    )
    parser.add_argument(
        "--hazard-delay",
        type=float,
        default=60.0,
        help="Seconds after start to trigger the scripted flood hazard.",
    )
    parser.add_argument(
        "--max-ticks",
        type=int,
        default=None,
        help="Optional maximum number of ticks to run.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Log every published event to stdout.",
    )
    args = parser.parse_args()

    world = create_seed_world(seed=args.seed)
    event_bus: EventBus = get_event_bus()
    if args.verbose:
        event_bus = VerboseEventBus(event_bus)
    sim = Simulator(
        world=world,
        event_bus=event_bus,
        tick_interval=args.tick_interval,
        hazard_trigger_seconds=args.hazard_delay,
    )

    print(
        f"Starting simulator (seed={args.seed}, tick={args.tick_interval}s, "
        f"hazard_at={args.hazard_delay}s, bus={type(event_bus).__name__})"
    )
    try:
        sim.run(max_ticks=args.max_ticks)
    except KeyboardInterrupt:
        print("Simulator stopped.")


if __name__ == "__main__":
    main()
