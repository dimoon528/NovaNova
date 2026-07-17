from __future__ import annotations

import copy
import json
import logging
from abc import ABC, abstractmethod
from typing import Any

from langgraph.checkpoint.memory import MemorySaver

from app.agent_runtime.exceptions import CheckpointError
from app.agent_runtime.state.models import AgentState

logger = logging.getLogger(__name__)

DEFAULT_CHECKPOINT_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days


class CheckpointManager(ABC):
    """Interface for saving and restoring workflow execution state."""

    @abstractmethod
    def save(self, execution_id: str, state: AgentState) -> None:
        """Persist workflow state for the given execution."""

    @abstractmethod
    def load(self, execution_id: str) -> AgentState | None:
        """Load persisted workflow state, or None if not found."""

    @abstractmethod
    def delete(self, execution_id: str) -> bool:
        """Remove persisted state. Returns True if an entry was removed."""

    @abstractmethod
    def get_checkpointer(self) -> Any:
        """Return LangGraph-compatible checkpointer instance."""


class InMemoryCheckpointManager(CheckpointManager):
    """In-memory checkpoint store for development and testing."""

    def __init__(self) -> None:
        self._store: dict[str, AgentState] = {}
        self._checkpointer = MemorySaver()

    def save(self, execution_id: str, state: AgentState) -> None:
        if not execution_id:
            raise CheckpointError("execution_id is required to save checkpoint")
        self._store[execution_id] = copy.deepcopy(state)

    def load(self, execution_id: str) -> AgentState | None:
        if not execution_id:
            raise CheckpointError("execution_id is required to load checkpoint")
        stored = self._store.get(execution_id)
        return copy.deepcopy(stored) if stored is not None else None

    def delete(self, execution_id: str) -> bool:
        if not execution_id:
            raise CheckpointError("execution_id is required to delete checkpoint")
        return self._store.pop(execution_id, None) is not None

    def get_checkpointer(self) -> MemorySaver:
        return self._checkpointer


class RedisCheckpointManager(CheckpointManager):
    """Redis-backed AgentState checkpoints for approval resume across restarts.

    LangGraph's in-process MemorySaver remains for single-run graph internals;
    durable resume uses this explicit AgentState snapshot (same contract as
    AgentRuntime.resume / stream_resume).
    """

    def __init__(
        self,
        redis_client: Any,
        *,
        ttl_seconds: int = DEFAULT_CHECKPOINT_TTL_SECONDS,
        key_prefix: str = "exec:checkpoint:",
        fallback: CheckpointManager | None = None,
    ) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds
        self._prefix = key_prefix
        self._fallback = fallback or InMemoryCheckpointManager()
        self._checkpointer = MemorySaver()

    def _key(self, execution_id: str) -> str:
        return f"{self._prefix}{execution_id}"

    def save(self, execution_id: str, state: AgentState) -> None:
        if not execution_id:
            raise CheckpointError("execution_id is required to save checkpoint")
        self._fallback.save(execution_id, state)
        try:
            payload = json.dumps(dict(state), default=str, ensure_ascii=False)
            self._redis.set(self._key(execution_id), payload, ex=self._ttl)
        except Exception as exc:
            logger.warning(
                "redis checkpoint save failed | execution_id=%s error=%s",
                execution_id,
                exc,
            )

    def load(self, execution_id: str) -> AgentState | None:
        if not execution_id:
            raise CheckpointError("execution_id is required to load checkpoint")
        try:
            raw = self._redis.get(self._key(execution_id))
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return AgentState(**data)
        except Exception as exc:
            logger.warning(
                "redis checkpoint load failed | execution_id=%s error=%s",
                execution_id,
                exc,
            )
        return self._fallback.load(execution_id)

    def delete(self, execution_id: str) -> bool:
        if not execution_id:
            raise CheckpointError("execution_id is required to delete checkpoint")
        removed = self._fallback.delete(execution_id)
        try:
            deleted = self._redis.delete(self._key(execution_id))
            return bool(deleted) or removed
        except Exception as exc:
            logger.warning(
                "redis checkpoint delete failed | execution_id=%s error=%s",
                execution_id,
                exc,
            )
            return removed

    def get_checkpointer(self) -> MemorySaver:
        return self._checkpointer


def create_checkpoint_manager(
    *,
    redis_url: str | None = None,
    ttl_seconds: int = DEFAULT_CHECKPOINT_TTL_SECONDS,
) -> CheckpointManager:
    if not redis_url:
        return InMemoryCheckpointManager()
    try:
        import redis

        client = redis.from_url(redis_url, encoding="utf-8", decode_responses=True)
        client.ping()
        logger.info("checkpoint manager using Redis")
        return RedisCheckpointManager(client, ttl_seconds=ttl_seconds)
    except Exception as exc:
        logger.warning("falling back to in-memory checkpoint manager | error=%s", exc)
        return InMemoryCheckpointManager()
