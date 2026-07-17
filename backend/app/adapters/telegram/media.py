from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from app.adapters.telegram.models import InboundMedia
from app.adapters.telegram.sender import TelegramSender
from app.brand_style.extractor import BrandStyleExtractor
from app.core.config import Settings, get_settings
from app.document_intelligence.models import DocumentRepresentation
from app.file_processing.models import FileCategory
from app.file_processing.processor import FileProcessor
from app.llm.gateway import LLMGateway
from app.media.transcription import AudioTranscriber

logger = logging.getLogger(__name__)

_AUDIO_KINDS = {"voice", "audio", "video_note"}
_STYLE_CATEGORIES = {
    FileCategory.DOCX.value,
    FileCategory.PPTX.value,
    FileCategory.PDF.value,
}

_MIN_DOCUMENT_VISION_CHARS = 200
_MAX_STORED_IMAGE_BYTES = 400_000
_VISION_MAX_EDGE = 1600
_VISION_JPEG_QUALITY = 75

_DOCUMENT_VISION_SYSTEM = (
    "You extract text and structure from photos/screenshots of documents. "
    "Output a faithful transcription suitable for rebuilding the same DOCX. "
    "Never invent sections that are not visible. Never summarize into a marketing pitch."
)

_DOCUMENT_VISION_PROMPT = (
    "Это фото или скрин документа (или слайда). Извлеки содержимое МАКСИМАЛЬНО ПОЛНО "
    "для воссоздания того же документа в Word (DOCX).\n"
    "Обязательно:\n"
    "1) Заголовок документа (как на картинке)\n"
    "2) Все секции и подзаголовки по порядку\n"
    "3) Текст абзацев — дословно, насколько читаемо (не краткий пересказ)\n"
    "4) Таблицы: строки и ячейки\n"
    "5) Списки и важные блоки\n"
    "Пиши на языке документа. Если часть текста нечитаема — пометь [неразборчиво], "
    "но НЕ заменяй документ выдуманным КП/отчётом агентства."
)

_DOCUMENT_VISION_RETRY = (
    "Предыдущий ответ слишком короткий. Ещё раз: ПОЛНАЯ расшифровка текста со скрина "
    "по секциям. Минимум заголовок + все видимые разделы с текстом. Без маркетингового "
    "пересказа и без шаблона «услуги/цены/кейсы»."
)


@dataclass
class MediaIngestResult:
    """Enriched context + user-facing notes produced from inbound attachments."""

    context: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    processed: bool = False


class MediaIngestor:
    """Turns inbound attachments into model-readable context.

    Documents → extracted text, images → vision description (OCR fallback),
    audio → local Whisper transcript. Results land in run context so Executive
    and the document path see the same brief.
    """

    def __init__(
        self,
        downloader: TelegramSender | None = None,
        *,
        file_processor: FileProcessor | None = None,
        gateway: LLMGateway | None = None,
        transcriber: AudioTranscriber | None = None,
        settings: Settings | None = None,
        brand_extractor: BrandStyleExtractor | None = None,
    ) -> None:
        self._downloader = downloader
        self._files = file_processor or FileProcessor()
        self._gateway = gateway
        self._settings = settings or get_settings()
        self._transcriber = transcriber or AudioTranscriber(self._settings)
        self._brand_extractor = brand_extractor or BrandStyleExtractor()

    async def ingest(
        self,
        media: list[InboundMedia],
        *,
        user_input: str,
        payloads: dict[str, bytes] | None = None,
    ) -> MediaIngestResult:
        result = MediaIngestResult()
        if not media:
            return result

        documents: list[dict[str, Any]] = []
        images: list[dict[str, Any]] = []
        transcripts: list[dict[str, Any]] = []

        for item in media:
            data = await self._resolve_bytes(item, payloads)
            if data is None:
                result.notes.append(f"Не удалось скачать вложение ({item.kind}).")
                continue

            try:
                if item.kind == "document":
                    self._ingest_document(item, data, documents, result)
                elif item.kind == "photo":
                    await self._ingest_image(item, data, images, result, user_input)
                elif item.kind in _AUDIO_KINDS:
                    await self._ingest_audio(item, data, transcripts, result)
            except Exception as exc:  # noqa: BLE001 - attachment failure must not break chat
                logger.warning("media ingest failed | kind=%s error=%s", item.kind, exc)
                result.notes.append(f"Не удалось обработать вложение ({item.kind}).")

        if documents:
            result.context["attached_documents"] = documents
            source_brand = next(
                (doc.get("brand_profile") for doc in documents if isinstance(doc, dict) and doc.get("brand_profile")),
                None,
            )
            if source_brand is not None:
                # Kept until attachment_rewrite promotes it over agency brand.
                result.context["source_brand_profile"] = source_brand
                result.notes.append("Оформление исходного документа учтено.")
        if images:
            result.context["attached_images"] = images
        if transcripts:
            result.context["attached_transcripts"] = transcripts
        result.processed = bool(documents or images or transcripts)
        return result

    async def _resolve_bytes(
        self,
        item: InboundMedia,
        payloads: dict[str, bytes] | None,
    ) -> bytes | None:
        if payloads and item.file_id in payloads:
            return payloads[item.file_id]
        if self._downloader is None:
            return None
        try:
            return await self._downloader.download_file(item.file_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("download failed | file_id=%s error=%s", item.file_id, exc)
            return None

    def _ingest_document(
        self,
        item: InboundMedia,
        data: bytes,
        documents: list[dict[str, Any]],
        result: MediaIngestResult,
    ) -> None:
        filename = item.filename or "document"
        extracted = self._files.process_bytes(data, filename, mime_type=item.mime_type)
        text = (extracted.text or "").strip()
        limit = int(getattr(self._settings, "attachment_max_chars", 6000))
        truncated = len(text) > limit
        doc: dict[str, Any] = {
            "title": filename,
            "mime_type": item.mime_type,
            "pages": extracted.pages,
            "text": text[:limit],
            "truncated": truncated,
        }
        brand = self._extract_attachment_brand(data, filename=filename, mime_type=item.mime_type)
        if brand is not None:
            doc["brand_profile"] = brand
        documents.append(doc)
        result.notes.append(f"Документ «{filename}» прочитан.")

    def _extract_attachment_brand(
        self,
        data: bytes,
        *,
        filename: str,
        mime_type: str | None,
    ) -> dict[str, Any] | None:
        try:
            detected = self._files.detect(filename, mime_type=mime_type, data=data)
            category = detected.category.value
            if category not in _STYLE_CATEGORIES:
                return None
            representation = DocumentRepresentation(
                artifact_id=uuid4(),
                title=filename,
                document_type=category,
            )
            profile = self._brand_extractor.extract(
                representation,
                file_bytes=data,
                filename=filename,
                profile_name=f"Attachment style — {filename}",
            )
            dumped = profile.model_dump(mode="json")
            dumped.setdefault("metadata", {})["source"] = "attachment"
            return dumped
        except Exception as exc:  # noqa: BLE001 - style is best-effort
            logger.warning("attachment style extract failed | file=%s error=%s", filename, exc)
            return None

    async def _ingest_image(
        self,
        item: InboundMedia,
        data: bytes,
        images: list[dict[str, Any]],
        result: MediaIngestResult,
        user_input: str,
    ) -> None:
        document_mode = _wants_document_vision(user_input)
        vision_bytes, vision_mime = _compress_image_for_vision(data, item.mime_type or "image/jpeg")
        description: str | None = None
        if self._gateway is not None and getattr(self._settings, "vision_enabled", False):
            description = await self._extract_image_text(
                vision_bytes,
                mime_type=vision_mime,
                user_input=user_input,
                document_mode=document_mode,
            )

        if not description:
            try:
                extracted = self._files.process_bytes(
                    data, item.filename or "image.jpg", mime_type=item.mime_type
                )
                description = (extracted.text or "").strip() or None
            except Exception:  # noqa: BLE001
                description = None

        if description:
            entry: dict[str, Any] = {
                "description": description,
                "mime_type": item.mime_type,
                "filename": item.filename or "image.jpg",
                "chars": len(description),
            }
            # Keep a compressed copy for a second-pass extraction — never full Telegram originals.
            if document_mode and len(vision_bytes) <= _MAX_STORED_IMAGE_BYTES:
                entry["image_b64"] = base64.b64encode(vision_bytes).decode("ascii")
                entry["image_mime"] = vision_mime
            images.append(entry)
            logger.info(
                "image ingested | chars=%d document_mode=%s vision_bytes=%d",
                len(description),
                document_mode,
                len(vision_bytes),
            )
            if document_mode and len(description) < _MIN_DOCUMENT_VISION_CHARS:
                result.notes.append(
                    "Скрин прочитан слабо — попробую воссоздать по тому, что удалось разобрать. "
                    "Если результат неточный, пришлите более чёткое фото или PDF."
                )
            else:
                result.notes.append("Изображение проанализировано.")
        else:
            result.notes.append("Изображение получено, но распознать содержимое не удалось.")

    async def _extract_image_text(
        self,
        data: bytes,
        *,
        mime_type: str,
        user_input: str,
        document_mode: bool,
    ) -> str | None:
        assert self._gateway is not None
        prompt = _DOCUMENT_VISION_PROMPT if document_mode else (
            (user_input or "").strip() or "Опиши подробно, что изображено на картинке."
        )
        system = _DOCUMENT_VISION_SYSTEM if document_mode else None
        max_tokens = 4096 if document_mode else 1200
        try:
            text = (
                await self._gateway.vision(
                    prompt,
                    [(data, mime_type)],
                    system=system,
                    max_tokens=max_tokens,
                )
            ).strip()
        except Exception as exc:  # noqa: BLE001
            logger.warning("vision failed | error=%s", exc)
            return None

        if document_mode and len(text) < _MIN_DOCUMENT_VISION_CHARS:
            logger.warning(
                "vision extract too short, retrying | chars=%d",
                len(text),
            )
            try:
                retry = (
                    await self._gateway.vision(
                        _DOCUMENT_VISION_RETRY,
                        [(data, mime_type)],
                        system=_DOCUMENT_VISION_SYSTEM,
                        max_tokens=4096,
                    )
                ).strip()
                if len(retry) > len(text):
                    text = retry
            except Exception as exc:  # noqa: BLE001
                logger.warning("vision retry failed | error=%s", exc)
        return text or None

    async def _ingest_audio(
        self,
        item: InboundMedia,
        data: bytes,
        transcripts: list[dict[str, Any]],
        result: MediaIngestResult,
    ) -> None:
        transcript = await self._transcriber.transcribe(
            data,
            filename=item.filename or f"{item.kind}.ogg",
            mime_type=item.mime_type,
            language="ru",
        )
        if transcript:
            transcripts.append(
                {"transcript": transcript, "duration": item.duration, "kind": item.kind}
            )
            result.notes.append("Аудио расшифровано.")
        else:
            result.notes.append(
                "Аудио получено, но расшифровка недоступна. "
                "Включите локальный Whisper (TRANSCRIPTION_ENABLED)."
            )


def _wants_document_vision(user_input: str) -> bool:
    from app.adapters.telegram.chat_intent import is_attachment_transform_request, is_new_task

    text = (user_input or "").strip()
    if is_attachment_transform_request(text) or is_new_task(text):
        return True
    return bool(
        re.search(
            r"(документ|ворд|docx|pdf|такой\s+же|воспроизвед|воссозд|скрине?|фото)",
            text,
            re.IGNORECASE,
        )
    )


def _compress_image_for_vision(data: bytes, mime_type: str) -> tuple[bytes, str]:
    """Downscale/recompress photos so vision + context stay within model limits."""
    try:
        from io import BytesIO

        from PIL import Image

        image = Image.open(BytesIO(data))
        image = image.convert("RGB")
        width, height = image.size
        longest = max(width, height)
        if longest > _VISION_MAX_EDGE:
            scale = _VISION_MAX_EDGE / float(longest)
            image = image.resize(
                (max(1, int(width * scale)), max(1, int(height * scale))),
                Image.Resampling.LANCZOS,
            )
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=_VISION_JPEG_QUALITY, optimize=True)
        compressed = buffer.getvalue()
        if compressed and len(compressed) < len(data):
            logger.info(
                "image compressed for vision | before=%d after=%d size=%sx%s",
                len(data),
                len(compressed),
                image.size[0],
                image.size[1],
            )
            return compressed, "image/jpeg"
    except Exception as exc:  # noqa: BLE001
        logger.warning("image compress failed | error=%s", exc)
    return data, mime_type or "image/jpeg"
