from __future__ import annotations

from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Centralized configuration loaded from environment variables and .env."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    event_bus: str = Field(default="memory")
    redis_url: str = Field(default="redis://localhost:6379/0")
    simulation_seed: int = Field(default=42)
    sim_speed: float = Field(default=5.0, gt=0.0)
    speed_kmh: float = Field(default=30.0, gt=0.0)
    procurement_lead_min: float = Field(default=2.0, ge=0.0)
    approval_threshold_usd: float = Field(default=10_000.0, ge=0.0)
    inventory_low_threshold: float = Field(default=500.0, ge=0.0)
    weather_source: str = Field(default="simulated")

    llm_provider: str = Field(default="gemini")
    llm_model: str = Field(default="gemini-2.5-flash")
    gemini_api_key: str = Field(default="")
    llm_enabled: bool = Field(default=False)
    llm_timeout_s: float = Field(default=5.0, gt=0.0)

    ortools_time_limit_s: int = Field(default=1, ge=1)
    max_history: int = Field(default=500, ge=10)
    ws_position_throttle_ms: int = Field(default=500, ge=0)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
