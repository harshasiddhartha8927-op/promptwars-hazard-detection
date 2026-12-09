from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class DecisionRecord(BaseModel):
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    agent: str
    inputs: dict[str, Any]
    output: dict[str, Any]
    reasoning: str


class DecisionLog:
    """In-memory decision log with JSON export."""

    def __init__(self) -> None:
        self.records: list[DecisionRecord] = []

    def log(
        self,
        agent: str,
        inputs: dict[str, Any],
        output: dict[str, Any],
        reasoning: str,
    ) -> DecisionRecord:
        record = DecisionRecord(
            agent=agent,
            inputs=inputs,
            output=output,
            reasoning=reasoning,
        )
        self.records.append(record)
        return record

    def to_json(self, indent: int = 2) -> str:
        return json.dumps([r.model_dump() for r in self.records], indent=indent)
