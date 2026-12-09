from __future__ import annotations

import json
from collections import deque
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
    """Bounded in-memory decision log with JSON export."""

    def __init__(self, maxlen: int = 500) -> None:
        self.records: deque[DecisionRecord] = deque(maxlen=maxlen)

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
