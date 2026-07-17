from typing import Any

from app.adapters.telegram.flow import TelegramProductFlow
from app.adapters.telegram.handlers import TelegramMessageHandler
from app.adapters.telegram.mapper import TelegramMapper
from app.adapters.telegram.models import TelegramUpdate
from app.adapters.telegram.status_copy import UNSUPPORTED_MEDIA_DECLINED


class TelegramDispatcher:
    """Dispatches Telegram updates to product flow handlers."""

    def __init__(
        self,
        handler: TelegramMessageHandler,
        mapper: TelegramMapper | None = None,
        product_flow: TelegramProductFlow | None = None,
        sender=None,
    ) -> None:
        self._handler = handler
        self._mapper = mapper or TelegramMapper()
        self._flow = product_flow
        self._sender = sender

    async def dispatch(self, update: TelegramUpdate | dict[str, Any]) -> dict[str, Any] | None:
        if self._flow is not None:
            raw = update if isinstance(update, dict) else update.model_dump(by_alias=True)
            media_decline = _unsupported_media_decline_text(raw)
            if media_decline is not None:
                return await self._send_media_decline(raw, media_decline)

            parsed = update if isinstance(update, TelegramUpdate) else TelegramUpdate.model_validate(update)
            callback = self._mapper.map_callback(parsed)
            if callback is not None:
                return await self._flow.handle_callback(callback)
            request = self._mapper.map_update(parsed)
            if request is not None:
                return await self._flow.handle_message(request)
            return None

        request = self._mapper.map_update(update)
        if request is None:
            return None
        return await self._handler.handle(request)

    async def _send_media_decline(self, raw: dict[str, Any], text: str) -> dict[str, Any]:
        message = (raw.get("message") or {}) if isinstance(raw, dict) else {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        message_id = message.get("message_id")
        sender = self._sender or getattr(self._flow, "_sender", None)
        send_result = None
        if sender is not None and chat_id is not None:
            send_result = await sender.send_message(
                chat_id,
                text,
                reply_to_message_id=message_id,
            )
        return {
            "status": "declined",
            "intent": "unsupported_media",
            "reply": text,
            "send_result": send_result,
        }


def _unsupported_media_decline_text(raw: dict[str, Any]) -> str | None:
    """Decline only types without an ingest path (sticker / plain video).

    Photo, voice, audio, video_note, and documents are handled by MediaIngestor.
    """
    message = raw.get("message")
    if not isinstance(message, dict):
        return None
    if message.get("text") or message.get("caption"):
        return None
    if (
        message.get("photo")
        or message.get("document")
        or message.get("voice")
        or message.get("audio")
        or message.get("video_note")
    ):
        return None
    if message.get("video") or message.get("sticker"):
        return UNSUPPORTED_MEDIA_DECLINED
    return None
