from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from agents.weather import WeatherHazardAgent
from core.decisions import DecisionLog
from core.event_bus import InMemoryEventBus


@pytest.mark.asyncio
async def test_weather_agent_live_poll_publishes_hazard() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()

    async def fake_get(_url: str) -> dict:
        return {"current": {"rain": 30.0, "wind_speed_10m": 20.0}}

    agent = WeatherHazardAgent(event_bus=bus, decision_log=log, http_get=fake_get, weather_source="live")
    hazards: list[dict] = []

    async def collect() -> None:
        async for p in bus.subscribe("hazard.updated"):
            hazards.append(p)

    t = asyncio.create_task(collect())
    await asyncio.sleep(0)
    await agent.poll_once()
    await asyncio.sleep(0.02)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)

    assert len(hazards) == 1
    assert hazards[0]["severity"] == 4


@pytest.mark.asyncio
async def test_weather_agent_cache_fallback_on_error() -> None:
    bus = InMemoryEventBus()
    log = DecisionLog()
    calls = 0

    async def flaky_get(_url: str) -> dict:
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"current": {"rain": 2.0, "wind_speed_10m": 10.0}}
        raise RuntimeError("Open-Meteo unreachable")

    agent = WeatherHazardAgent(event_bus=bus, decision_log=log, http_get=flaky_get)
    degraded: list[dict] = []

    async def collect() -> None:
        async for p in bus.subscribe("system.degraded"):
            degraded.append(p)

    t = asyncio.create_task(collect())
    await asyncio.sleep(0)
    first = await agent.poll_once()
    assert first is not None
    second = await agent.poll_once()
    assert second == first
    await asyncio.sleep(0.02)
    t.cancel()
    await asyncio.gather(t, return_exceptions=True)

    assert agent.degraded is True
    assert len(degraded) == 1


def test_get_agents_endpoint() -> None:
    from api.main import app

    with TestClient(app) as client:
        resp = client.get("/agents")
        assert resp.status_code == 200
        data = resp.json()
        names = {a["name"] for a in data}
        assert names == {
            "weather_hazard",
            "route_safety",
            "dispatcher",
            "inventory",
            "demand",
            "procurement",
            "comms",
        }
