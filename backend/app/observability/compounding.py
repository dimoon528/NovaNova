"""Observation-only compounding metrics (revision rounds over time). Never affects Decision."""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from functools import lru_cache
from threading import Lock
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)

REDIS_EVENTS_KEY = "compounding:events"
REDIS_MAX_EVENTS = 10_000


@dataclass
class CompoundingEvent:
    client_id: str | None
    document_type: str
    niche: str | None
    revision_count: int
    recorded_at: datetime = field(default_factory=datetime.now)

    def to_json(self) -> str:
        payload = asdict(self)
        payload["recorded_at"] = self.recorded_at.isoformat()
        return json.dumps(payload, ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> CompoundingEvent:
        data = json.loads(raw)
        recorded_at = data.get("recorded_at")
        if isinstance(recorded_at, str):
            data["recorded_at"] = datetime.fromisoformat(recorded_at)
        return cls(**data)


class CompoundingObserver:
    """Sink for avg revision rounds by document type / niche."""

    def __init__(self) -> None:
        self._events: list[CompoundingEvent] = []
        self._lock = Lock()

    def record(
        self,
        *,
        revision_count: int,
        document_type: str = "document",
        niche: str | None = None,
        client_id: UUID | str | None = None,
    ) -> None:
        event = CompoundingEvent(
            client_id=str(client_id) if client_id else None,
            document_type=document_type or "document",
            niche=niche,
            revision_count=max(0, int(revision_count)),
        )
        with self._lock:
            self._events.append(event)
        logger.info(
            "compounding observed | doc_type=%s niche=%s revision_count=%d client_id=%s",
            event.document_type,
            event.niche,
            event.revision_count,
            event.client_id,
        )

    def _all_events(self) -> list[CompoundingEvent]:
        with self._lock:
            return list(self._events)

    def average_rounds(
        self,
        *,
        document_type: str | None = None,
        niche: str | None = None,
        client_id: UUID | str | None = None,
    ) -> float | None:
        filtered = self._filter_events(
            self._all_events(),
            document_type=document_type,
            niche=niche,
            client_id=client_id,
        )
        if not filtered:
            return None
        return round(sum(e.revision_count for e in filtered) / len(filtered), 2)

    def summary(self) -> dict[str, Any]:
        events = self._all_events()
        by_type: dict[str, list[int]] = defaultdict(list)
        for event in events:
            key = event.document_type
            if event.niche:
                key = f"{event.document_type}:{event.niche}"
            by_type[key].append(event.revision_count)
        return {
            "total_events": len(events),
            "averages": {
                key: round(sum(values) / len(values), 2) for key, values in by_type.items() if values
            },
        }

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    @staticmethod
    def _filter_events(
        events: list[CompoundingEvent],
        *,
        document_type: str | None = None,
        niche: str | None = None,
        client_id: UUID | str | None = None,
    ) -> list[CompoundingEvent]:
        client_key = str(client_id) if client_id else None
        return [
            event
            for event in events
            if (document_type is None or event.document_type == document_type)
            and (niche is None or event.niche == niche)
            and (client_key is None or event.client_id == client_key)
        ]


class RedisCompoundingObserver(CompoundingObserver):
    """Redis-backed compounding events — survives process restart."""

    def __init__(
        self,
        redis_client: Any,
        *,
        fallback: CompoundingObserver | None = None,
        events_key: str = REDIS_EVENTS_KEY,
        max_events: int = REDIS_MAX_EVENTS,
    ) -> None:
        super().__init__()
        self._redis = redis_client
        self._fallback = fallback or CompoundingObserver()
        self._events_key = events_key
        self._max_events = max_events

    def record(
        self,
        *,
        revision_count: int,
        document_type: str = "document",
        niche: str | None = None,
        client_id: UUID | str | None = None,
    ) -> None:
        self._fallback.record(
            revision_count=revision_count,
            document_type=document_type,
            niche=niche,
            client_id=client_id,
        )
        event = CompoundingEvent(
            client_id=str(client_id) if client_id else None,
            document_type=document_type or "document",
            niche=niche,
            revision_count=max(0, int(revision_count)),
        )
        try:
            self._redis.lpush(self._events_key, event.to_json())
            self._redis.ltrim(self._events_key, 0, self._max_events - 1)
        except Exception as exc:
            logger.warning("compounding redis persist failed | error=%s", exc)

    def _all_events(self) -> list[CompoundingEvent]:
        events = self._fallback._all_events()
        try:
            raw_items = self._redis.lrange(self._events_key, 0, self._max_events - 1)
            redis_events = [CompoundingEvent.from_json(item) for item in raw_items]
        except Exception as exc:
            logger.warning("compounding redis read failed | error=%s", exc)
            return events

        merged: dict[str, CompoundingEvent] = {}
        for event in redis_events + events:
            key = (
                f"{event.recorded_at.isoformat()}|{event.document_type}|"
                f"{event.niche}|{event.client_id}|{event.revision_count}"
            )
            merged[key] = event
        return list(merged.values())

    def clear(self) -> None:
        super().clear()
        self._fallback.clear()
        try:
            self._redis.delete(self._events_key)
        except Exception as exc:
            logger.warning("compounding redis clear failed | error=%s", exc)


def create_compounding_observer(*, redis_url: str | None = None) -> CompoundingObserver:
    if not redis_url:
        return CompoundingObserver()
    try:
        import redis

        client = redis.from_url(redis_url, encoding="utf-8", decode_responses=True)
        client.ping()
        return RedisCompoundingObserver(client)
    except Exception as exc:
        logger.warning("compounding redis unavailable, using in-memory | error=%s", exc)
        return CompoundingObserver()


_default_observer: CompoundingObserver | None = None


def get_compounding_observer() -> CompoundingObserver:
    global _default_observer
    if _default_observer is None:
        from app.core.config import get_settings

        _default_observer = create_compounding_observer(redis_url=get_settings().redis_url)
    return _default_observer


def reset_compounding_observer_for_tests(*, observer: CompoundingObserver | None = None) -> None:
    global _default_observer
    _default_observer = observer or CompoundingObserver()
