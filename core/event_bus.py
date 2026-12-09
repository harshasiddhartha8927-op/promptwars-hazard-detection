from __future__ import annotations

import asyncio
import json
import os
from abc import ABC, abstractmethod
from collections import defaultdict
from typing import Any, AsyncIterator

import redis


class EventBus(ABC):
    """Abstract event bus interface for publishing and subscribing to streams."""

    @abstractmethod
    def publish(self, stream: str, payload: dict[str, Any]) -> None:
        """Publish an event payload to the given stream."""

    @abstractmethod
    async def subscribe(self, stream: str) -> AsyncIterator[dict[str, Any]]:
        """Yield event payloads published to the given stream."""
        yield {}  # pragma: no cover


class InMemoryEventBus(EventBus):
    """In-memory event bus backed by asyncio.Queue per subscriber."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)

    def publish(self, stream: str, payload: dict[str, Any]) -> None:
        for queue in list(self._subscribers.get(stream, [])):
            queue.put_nowait(payload)

    async def subscribe(self, stream: str) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[stream].append(queue)
        try:
            while True:
                yield await queue.get()
        finally:
            if queue in self._subscribers[stream]:
                self._subscribers[stream].remove(queue)


class RedisEventBus(EventBus):
    """Redis Streams event bus."""

    def __init__(self, redis_url: str | None = None) -> None:
        url = redis_url or os.getenv("REDIS_URL", "redis://localhost:6379/0")
        self._client = redis.Redis.from_url(url, decode_responses=True)

    def publish(self, stream: str, payload: dict[str, Any]) -> None:
        self._client.xadd(stream, {"data": json.dumps(payload)})

    async def subscribe(self, stream: str) -> AsyncIterator[dict[str, Any]]:
        last_id = "$"
        while True:
            entries = await asyncio.to_thread(
                self._client.xread, {stream: last_id}, block=1000, count=10
            )
            if not entries:
                continue
            for _stream_name, messages in entries:
                for msg_id, fields in messages:
                    last_id = msg_id
                    yield json.loads(fields["data"])


def get_event_bus(backend: str | None = None) -> EventBus:
    """Select event bus backend via EVENT_BUS env var ('redis' or 'memory', default 'memory')."""
    selected = (backend or os.getenv("EVENT_BUS", "memory")).strip().lower()
    if selected == "redis":
        return RedisEventBus()
    if selected == "memory":
        return InMemoryEventBus()
    raise ValueError(f"Unsupported EVENT_BUS backend: {selected!r}")
