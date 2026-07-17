from __future__ import annotations

import json
import logging
from functools import lru_cache
from threading import Lock
from typing import Any

from app.orchestration.models import ExecutionRecord, ExecutionState

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days


class ExecutionStore:
    """Process-local store for orchestration lifecycle and API lookups."""

    def __init__(self) -> None:
        self._records: dict[str, ExecutionRecord] = {}
        self._lock = Lock()

    def save(self, record: ExecutionRecord) -> None:
        with self._lock:
            self._records[record.execution_id] = record

    def get(self, execution_id: str) -> ExecutionRecord | None:
        with self._lock:
            return self._records.get(execution_id)

    def update_state(self, execution_id: str, state: ExecutionState) -> ExecutionRecord | None:
        with self._lock:
            record = self._records.get(execution_id)
            if record is None:
                return None
            record.state = state
            self._records[execution_id] = record
            return record

    def list_ids(self) -> list[str]:
        with self._lock:
            return list(self._records.keys())


class RedisExecutionStore:
    """Redis-backed execution store — survives process restart."""

    def __init__(
        self,
        redis_client: Any,
        *,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        key_prefix: str = "exec:record:",
        fallback: ExecutionStore | None = None,
    ) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds
        self._prefix = key_prefix
        self._fallback = fallback or ExecutionStore()

    def _key(self, execution_id: str) -> str:
        return f"{self._prefix}{execution_id}"

    def save(self, record: ExecutionRecord) -> None:
        self._fallback.save(record)
        try:
            self._redis.set(self._key(record.execution_id), record.model_dump_json(), ex=self._ttl)
        except Exception as exc:
            logger.warning(
                "redis execution save failed | execution_id=%s error=%s",
                record.execution_id,
                exc,
            )

    def get(self, execution_id: str) -> ExecutionRecord | None:
        try:
            raw = self._redis.get(self._key(execution_id))
            if raw:
                return ExecutionRecord.model_validate_json(raw)
        except Exception as exc:
            logger.warning(
                "redis execution get failed | execution_id=%s error=%s",
                execution_id,
                exc,
            )
        return self._fallback.get(execution_id)

    def update_state(self, execution_id: str, state: ExecutionState) -> ExecutionRecord | None:
        record = self.get(execution_id)
        if record is None:
            return None
        record.state = state
        self.save(record)
        return record

    def list_ids(self) -> list[str]:
        try:
            keys = self._redis.keys(f"{self._prefix}*")
            return [str(k).removeprefix(self._prefix) for k in keys]
        except Exception as exc:
            logger.warning("redis execution list failed | error=%s", exc)
            return self._fallback.list_ids()


def create_execution_store(*, redis_url: str | None = None, ttl_seconds: int = DEFAULT_TTL_SECONDS):
    """Prefer Redis when reachable; otherwise process-local store."""
    if not redis_url:
        return ExecutionStore()
    try:
        import redis

        client = redis.from_url(redis_url, encoding="utf-8", decode_responses=True)
        client.ping()
        logger.info("execution store using Redis")
        return RedisExecutionStore(client, ttl_seconds=ttl_seconds)
    except Exception as exc:
        logger.warning("falling back to in-memory execution store | error=%s", exc)
        return ExecutionStore()


@lru_cache
def get_execution_store_singleton():
    from app.core.config import get_settings

    settings = get_settings()
    return create_execution_store(
        redis_url=settings.redis_url,
        ttl_seconds=getattr(settings, "execution_store_ttl_seconds", DEFAULT_TTL_SECONDS),
    )
