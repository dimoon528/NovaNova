"""Lightweight LLM cost metering and threshold alerts (log / optional webhook)."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)

# Rough OpenRouter-ish USD per 1M tokens (prompt / completion averaged).
_MODEL_RATES_USD_PER_1M: dict[str, float] = {
    "deepseek/deepseek-chat": 0.30,
    "openai/gpt-4o-mini": 0.30,
    "anthropic/claude-sonnet-4": 6.0,
    "openai/gpt-4o": 5.0,
}
_DEFAULT_RATE = 1.0


def estimate_cost_usd(*, model: str, prompt_tokens: int, completion_tokens: int) -> float:
    rate = _MODEL_RATES_USD_PER_1M.get(model, _DEFAULT_RATE)
    total = max(0, prompt_tokens) + max(0, completion_tokens)
    return (total / 1_000_000.0) * rate


class CostAlertTracker:
    """Process-local + optional Redis counters for daily cost / LLM errors."""

    def __init__(
        self,
        *,
        redis_client: Any | None = None,
        cost_alert_usd_per_day: float = 50.0,
        error_alert_threshold: int = 20,
        webhook_url: str = "",
        key_prefix: str = "ops:llm:",
    ) -> None:
        self._redis = redis_client
        self._cost_limit = cost_alert_usd_per_day
        self._error_limit = error_alert_threshold
        self._webhook_url = (webhook_url or "").strip()
        self._prefix = key_prefix
        self._local_cost: dict[str, float] = {}
        self._local_errors: dict[str, int] = {}
        self._alerted_cost: set[str] = set()
        self._alerted_errors: set[str] = set()

    def _day(self) -> str:
        return date.today().isoformat()

    def record_success(
        self,
        *,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        trace_id: str | None = None,
    ) -> float:
        cost = estimate_cost_usd(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
        day = self._day()
        total = self._incr_cost(day, cost)
        logger.info(
            "llm_cost | model=%s prompt_tokens=%d completion_tokens=%d "
            "cost_usd=%.6f day_total_usd=%.4f trace_id=%s",
            model,
            prompt_tokens,
            completion_tokens,
            cost,
            total,
            trace_id or "-",
        )
        if self._cost_limit > 0 and total >= self._cost_limit and day not in self._alerted_cost:
            self._alerted_cost.add(day)
            self._emit_alert(
                f"LLM daily cost alert: ${total:.2f} >= ${self._cost_limit:.2f} (day={day})"
            )
        return cost

    def record_error(self, *, error: str, trace_id: str | None = None) -> None:
        day = self._day()
        count = self._incr_errors(day)
        logger.warning(
            "llm_error_counted | count=%d day=%s trace_id=%s error=%s",
            count,
            day,
            trace_id or "-",
            error[:300],
        )
        if self._error_limit > 0 and count >= self._error_limit and day not in self._alerted_errors:
            self._alerted_errors.add(day)
            self._emit_alert(
                f"LLM error alert: {count} failures today >= {self._error_limit} (day={day})"
            )

    def _incr_cost(self, day: str, amount: float) -> float:
        if self._redis is not None:
            try:
                key = f"{self._prefix}cost:{day}"
                total = float(self._redis.incrbyfloat(key, amount))
                self._redis.expire(key, 60 * 60 * 48)
                return total
            except Exception as exc:
                logger.warning("redis cost incr failed | error=%s", exc)
        self._local_cost[day] = self._local_cost.get(day, 0.0) + amount
        return self._local_cost[day]

    def _incr_errors(self, day: str) -> int:
        if self._redis is not None:
            try:
                key = f"{self._prefix}errors:{day}"
                total = int(self._redis.incr(key))
                self._redis.expire(key, 60 * 60 * 48)
                return total
            except Exception as exc:
                logger.warning("redis error incr failed | error=%s", exc)
        self._local_errors[day] = self._local_errors.get(day, 0) + 1
        return self._local_errors[day]

    def _emit_alert(self, message: str) -> None:
        logger.error("ALERT | %s", message)
        if not self._webhook_url:
            return
        try:
            import httpx

            httpx.post(self._webhook_url, json={"text": message}, timeout=5.0)
        except Exception as exc:
            logger.warning("alert webhook failed | error=%s", exc)


_tracker: CostAlertTracker | None = None


def get_cost_alert_tracker() -> CostAlertTracker:
    global _tracker
    if _tracker is None:
        from app.core.config import get_settings

        settings = get_settings()
        redis_client = None
        try:
            import redis

            client = redis.from_url(settings.redis_url, encoding="utf-8", decode_responses=True)
            client.ping()
            redis_client = client
        except Exception:
            redis_client = None
        _tracker = CostAlertTracker(
            redis_client=redis_client,
            cost_alert_usd_per_day=getattr(settings, "llm_cost_alert_usd_per_day", 50.0),
            error_alert_threshold=getattr(settings, "llm_error_alert_threshold", 20),
            webhook_url=getattr(settings, "alert_webhook_url", "") or "",
        )
    return _tracker


def reset_cost_alert_tracker_for_tests(tracker: CostAlertTracker | None = None) -> None:
    global _tracker
    _tracker = tracker
