"""User-facing copy for Telegram status and honest refusals. No capability/node names."""

from __future__ import annotations

from app.llm.exceptions import (
    LLMAuthenticationError,
    LLMConfigurationError,
    LLMInsufficientCreditsError,
    LLMError,
)


LLM_UNAVAILABLE = (
    "Сейчас не могу обратиться к языковой модели. "
    "Попробуйте позже — если повторится, проверьте доступ OpenRouter (ключ / кредиты)."
)

UNSUPPORTED_MEDIA_DECLINED = (
    "Этот тип вложения пока не поддерживаю. "
    "Опишите задачу текстом."
)

VOICE_LISTENING = "Слушаю голосовое…"

VOICE_TRANSCRIPTION_FAILED = (
    "Голосовое получил, но расшифровать не удалось. "
    "Напишите текстом или попробуйте ещё раз чуть позже."
)

CAPABILITY_UNAVAILABLE = (
    "Эту задачу пока выполнить не могу — нужный навык ещё не подключён. "
    "Опишите иначе или упростите запрос."
)

PROGRESS_WORKING = "Работаю над задачей…"


def format_llm_unavailable(exc: BaseException | None = None) -> str:
    if isinstance(exc, LLMInsufficientCreditsError):
        return (
            "Сейчас нет доступа к модели: закончились кредиты OpenRouter. "
            "Пополните баланс или обновите ключ — иначе задачи не выполнятся."
        )
    if isinstance(exc, LLMAuthenticationError):
        return (
            "Сейчас нет доступа к модели: неверный или просроченный ключ OpenRouter. "
            "Проверьте OPENROUTER_API_KEY."
        )
    if isinstance(exc, LLMConfigurationError):
        return (
            "Языковая модель не настроена (нет OPENROUTER_API_KEY). "
            "Без этого умные ответы и задачи недоступны."
        )
    if isinstance(exc, LLMError):
        return LLM_UNAVAILABLE
    return LLM_UNAVAILABLE
