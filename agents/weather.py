from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

from core.decisions import DecisionLog
from core.event_bus import EventBus


@dataclass
class WeatherThresholds:
    rain_mm_sev3: float = 10.0
    rain_mm_sev4: float = 25.0
    rain_mm_sev5: float = 50.0
    wind_kmh_sev3: float = 50.0


class WeatherHazardAgent:
    """Polls Open-Meteo for weather/flood risk, caches last good result, and falls back on error."""

    def __init__(
        self,
        event_bus: EventBus,
        decision_log: DecisionLog,
        lat: float = 44.4268,
        lon: float = 26.1025,
        poll_interval_s: float = 30.0,
        thresholds: WeatherThresholds | None = None,
        http_get: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        weather_source: str | None = None,
    ) -> None:
        self.event_bus = event_bus
        self.decision_log = decision_log
        self.lat = lat
        self.lon = lon
        self.poll_interval_s = poll_interval_s
        self.thresholds = thresholds or WeatherThresholds()
        self._http_get = http_get
        self.weather_source = (
            weather_source or os.getenv("WEATHER_SOURCE", "simulated")
        ).strip().lower()
        self._last_good: dict[str, Any] | None = None
        self.degraded = False

    async def _fetch_open_meteo(self) -> dict[str, Any]:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={self.lat}&longitude={self.lon}"
            f"&current=precipitation,rain,wind_speed_10m"
        )
        if self._http_get is not None:
            return await self._http_get(url)
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.json()

    def _compute_severity(self, data: dict[str, Any]) -> int:
        current = data.get("current", {})
        rain = float(current.get("rain", current.get("precipitation", 0.0)) or 0.0)
        wind = float(current.get("wind_speed_10m", 0.0) or 0.0)
        if rain >= self.thresholds.rain_mm_sev5:
            return 5
        if rain >= self.thresholds.rain_mm_sev4:
            return 4
        if rain >= self.thresholds.rain_mm_sev3 or wind >= self.thresholds.wind_kmh_sev3:
            return 3
        return 1

    async def poll_once(self) -> dict[str, Any] | None:
        try:
            data = await self._fetch_open_meteo()
            self._last_good = data
            self.degraded = False
            severity = self._compute_severity(data)
            if severity >= 3:
                hazard = {
                    "id": "hazard-weather-live",
                    "polygon": [
                        [self.lat - 0.003, self.lon - 0.004],
                        [self.lat - 0.003, self.lon + 0.004],
                        [self.lat + 0.003, self.lon + 0.004],
                        [self.lat + 0.003, self.lon - 0.004],
                    ],
                    "type": "flood",
                    "severity": severity,
                }
                self.decision_log.log(
                    agent="weather_hazard",
                    inputs={"source": "open-meteo", "current": data.get("current", {})},
                    output={"event": "hazard.updated", "severity": severity},
                    reasoning=f"Open-Meteo weather risk triggered flood hazard (severity {severity})",
                )
                self.event_bus.publish("hazard.updated", hazard)
            return data
        except Exception as exc:
            self.degraded = True
            notice = {
                "degraded": True,
                "service": "weather_feed",
                "message": f"Weather feed down ({type(exc).__name__}): using cached hazard data",
            }
            self.decision_log.log(
                agent="weather_hazard",
                inputs={"source": "open-meteo", "has_cache": self._last_good is not None},
                output={"event": "system.degraded", **notice},
                reasoning=notice["message"],
            )
            self.event_bus.publish("system.degraded", notice)
            return self._last_good

    async def run(self) -> None:
        if self.weather_source != "live":
            return
        while True:
            await self.poll_once()
            await asyncio.sleep(self.poll_interval_s)
