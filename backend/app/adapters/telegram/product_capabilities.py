"""Product capability copy for chat / executive (what NOVA actually can do)."""

from __future__ import annotations

import re

from app.core.config import Settings, get_settings

_CAPABILITY_QUESTION = re.compile(
    r"^\s*(ты\s+)?(умеешь|можешь|поддерживаешь|умеет|может|"
    r"есть\s+ли\s+у\s+тебя|"
    r"do\s+you|can\s+you)\b",
    re.IGNORECASE,
)

_VISUAL_TOPIC = re.compile(
    r"(визуал|оформлен|дизайн|верстк|макет|скрин|скриншот|"
    r"картин|фото|изображен|layout|visual|слайд)",
    re.IGNORECASE,
)


def build_chat_capabilities_block(settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    vision = "да" if settings.vision_enabled else "выключен на сервере"
    whisper = "да" if settings.transcription_enabled else "выключен на сервере"
    return f"""Твои реальные возможности (отвечай честно, по-русски):
- Создавать и править маркетинговые документы (КП, SWOT, презентации) → файлы DOCX/PPTX.
- Читать присланные PDF/DOCX и использовать текст в задачах.
- Анализировать визуал присланных изображений и скринов документов/слайдов (vision: {vision}).
- Расшифровывать голосовые (Whisper: {whisper}).
- Отвечать на вопросы в чате; для курсов/новостей опирайся на LIVE DATA, если оно есть.

Ограничения:
- Без вложения не видишь конкретный документ — попроси прислать файл или скрин.
- Визуальную верстку готового DOCX лучше оценивать по скрину/экспорту в PDF, не только по тексту.
"""


def is_capability_question(user_input: str) -> bool:
    text = (user_input or "").strip()
    return len(text) >= 8 and bool(_CAPABILITY_QUESTION.search(text))


def maybe_capability_reply(user_input: str, settings: Settings | None = None) -> str | None:
    """Deterministic answers to «умеешь ли ты…» about product capabilities."""
    text = (user_input or "").strip()
    if not is_capability_question(text):
        return None
    settings = settings or get_settings()

    if _VISUAL_TOPIC.search(text):
        if settings.vision_enabled:
            return (
                "Да. Пришли PDF/DOCX, фото или скрин страницы/слайда — разберу визуал: "
                "структуру, акценты, читаемость, соответствие бренду. "
                "Для картинок и скринов использую vision; для документов — текст + при необходимости скрин."
            )
        return (
            "Могу анализировать содержание присланных документов (PDF/DOCX). "
            "Визуал по скринам/фото сейчас недоступен — vision выключен на сервере. "
            "Пришли файл или включите vision в конфиге."
        )

    return (
        "Кратко: делаю маркетинговые документы (КП, SWOT, презентации), читаю вложения, "
        "анализирую фото/скрины (vision), расшифровываю голос. "
        "На простые вопросы отвечаю текстом. Опиши задачу или пришли файл."
    )
