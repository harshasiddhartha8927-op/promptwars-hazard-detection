from __future__ import annotations

from core.llm import LLMClient
from simulation.seed import create_seed_world
from simulation.simulator import Simulator


def test_no_empty_delivery_completed() -> None:
    world = create_seed_world(seed=42)
    for v in world.vehicles:
        v.load = {}  # empty load

    events: list[tuple[str, dict]] = []

    class CaptureBus:
        def publish(self, stream: str, payload: dict) -> None:
            events.append((stream, payload))

    sim_time = 0.0
    sim = Simulator(world=world, event_bus=CaptureBus(), time_fn=lambda: sim_time)
    for _ in range(300):
        sim.step()
        sim_time += 2.0

    deliveries = [e for e in events if e[0] == "delivery.completed"]
    assert len(deliveries) == 0


def test_baseline_and_swarm_are_independent() -> None:
    from api.main import run_naive_baseline

    res1 = run_naive_baseline(seed=42)
    res2 = run_naive_baseline(seed=42)
    assert res1 == res2
    assert res1["routes_through_hazards"] >= 1


def test_llm_fallback_reason_logged() -> None:
    import asyncio

    llm = LLMClient(provider="gemini", api_key="", enabled=True)
    res = asyncio.run(llm.complete("test"))
    assert res is None
    assert llm.last_fallback_reason == "LLM off: no API key"
