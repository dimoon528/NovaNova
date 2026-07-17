"""Durable Telegram conversation store (Redis) with in-memory fallback."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from app.adapters.telegram.conversation_store import (
    TelegramConversationState,
    TelegramConversationStore,
)

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 60 * 60 * 24 * 14  # 14 days


class RedisTelegramConversationStore:
    """Sync Redis-backed store so Telegram multi-turn UX survives process restart."""

    def __init__(
        self,
        redis_client: Any,
        *,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        key_prefix: str = "tg:convo:",
        fallback: TelegramConversationStore | None = None,
    ) -> None:
        self._redis = redis_client
        self._ttl = ttl_seconds
        self._prefix = key_prefix
        self._fallback = fallback or TelegramConversationStore()

    def _key(self, telegram_user_id: int) -> str:
        return f"{self._prefix}{telegram_user_id}"

    def get(self, telegram_user_id: int) -> TelegramConversationState | None:
        try:
            raw = self._redis.get(self._key(telegram_user_id))
            if raw:
                return TelegramConversationState.model_validate_json(raw)
        except Exception as exc:
            logger.warning("redis conversation get failed | user_id=%s error=%s", telegram_user_id, exc)
        return self._fallback.get(telegram_user_id)

    def get_or_create(self, telegram_user_id: int, telegram_chat_id: int) -> TelegramConversationState:
        existing = self.get(telegram_user_id)
        if existing is not None:
            if existing.telegram_chat_id != telegram_chat_id:
                existing.telegram_chat_id = telegram_chat_id
                self.save(existing)
            return existing
        state = TelegramConversationState(
            telegram_user_id=telegram_user_id,
            telegram_chat_id=telegram_chat_id,
        )
        self.save(state)
        return state

    def save(self, state: TelegramConversationState) -> None:
        state.updated_at = datetime.now()
        self._fallback.save(state)
        try:
            payload = state.model_dump_json()
            self._redis.set(self._key(state.telegram_user_id), payload, ex=self._ttl)
        except Exception as exc:
            logger.warning(
                "redis conversation save failed | user_id=%s error=%s",
                state.telegram_user_id,
                exc,
            )

    def clear_flow(self, telegram_user_id: int) -> None:
        from app.adapters.telegram.conversation_store import TelegramFlowMode

        state = self.get(telegram_user_id)
        if state is None:
            return
        state.flow_mode = TelegramFlowMode.IDLE
        state.progress_message_id = None
        state.revision_prompted_at = None
        self.save(state)


def create_conversation_store(*, redis_url: str | None = None) -> Any:
    """Build Redis store when URL is set; otherwise process-local store."""
    if not redis_url:
        return TelegramConversationStore()
    try:
        import redis

        client = redis.from_url(redis_url, encoding="utf-8", decode_responses=True)
        client.ping()
        return RedisTelegramConversationStore(client)
    except Exception as exc:
        logger.warning("falling back to in-memory conversation store | error=%s", exc)
        return TelegramConversationStore()
