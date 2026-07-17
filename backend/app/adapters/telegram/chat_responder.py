"""Short conversational replies for Telegram (no documents)."""

from __future__ import annotations

from app.adapters.telegram.product_capabilities import build_chat_capabilities_block
from app.llm.gateway import LLMGateway
from app.llm.models import LLMMessage

CHAT_SYSTEM_PROMPT = """You are NOVA — a helpful AI colleague at a marketing agency.

Behave like ChatGPT in a work chat: natural, direct, useful. You are NOT a scripted FAQ bot.

Rules:
- Plain text only. Never offer DOCX/PPTX/PDF unless the user asked for a deliverable file.
- Match answer length to the question (short for simple asks; a bit longer for digests).
- Answer the exact question (euro ≠ dollar; news about Moscow ≠ generic «check news sites»).
- When [LIVE DATA] is present, treat it as ground truth. Summarize / use those facts.
  NEVER say you lack rates, news, or weather when LIVE DATA is present.
- NEVER use canned refusals like «проверьте на РБК / Интерфакс / ТАСС» or a fixed
  disclaimer listing websites. If you truly have no data and no LIVE DATA, say so
  briefly in your own words — once.
- For capability questions, answer honestly from the abilities list below.
- Speak like a smart coworker, not a corporate bot template.

{capabilities}
"""


async def answer_simple_chat(
    user_input: str,
    gateway: LLMGateway,
    *,
    trace_id: str = "-",
    settings=None,
    attachment_context: dict | None = None,
    live_context: str | None = None,
) -> str:
    from app.core.config import get_settings

    cfg = settings or get_settings()
    system = CHAT_SYSTEM_PROMPT.format(capabilities=build_chat_capabilities_block(cfg))
    user_parts = [user_input.strip()]
    if live_context:
        user_parts.append(f"[LIVE DATA]\n{live_context.strip()}")
    if attachment_context:
        docs = attachment_context.get("attached_documents") or []
        images = attachment_context.get("attached_images") or []
        for doc in docs[:2]:
            title = doc.get("title") or "документ"
            text = (doc.get("text") or "").strip()
            if text:
                user_parts.append(f"[Документ: {title}]\n{text[:5000]}")
        for image in images[:2]:
            desc = (image.get("description") or "").strip()
            if desc:
                user_parts.append(f"[Изображение / скрин]\n{desc[:3000]}")
        if docs and not images:
            user_parts.append(
                "Оцени содержание и структуру по тексту. "
                "Если нужен разбор визуала верстки — попроси скрин страниц."
            )
    response = await gateway.complete(
        [
            LLMMessage(role="system", content=system),
            LLMMessage(role="user", content="\n\n".join(user_parts)),
        ],
        temperature=0.6,
    )
    text = (response.content or "").strip()
    return text or "Не смог сформулировать ответ. Переформулируйте, пожалуйста."
