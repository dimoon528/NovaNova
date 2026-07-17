"""Stage 7: multimodal input (Vision / Whisper / attachments) — consolidated gate."""

from __future__ import annotations

import pytest

from app.adapters.telegram.media import MediaIngestor
from app.adapters.telegram.models import InboundMedia
from app.adapters.telegram.sender import InMemoryTelegramSender
from app.api.health import check_vision, check_whisper
from app.core.config import Settings
from app.document_intelligence.ast.excerpt import document_excerpt
from app.file_processing.models import ExtractedContent
from app.quality.prompt import build_reviewer_user_message


class FakeFileProcessor:
    def process_bytes(self, data: bytes, filename: str, mime_type: str | None = None) -> ExtractedContent:
        return ExtractedContent(text=f"Extracted from {filename}", pages=1)


class FakeVisionGateway:
    async def vision(self, prompt, images, **kwargs):  # noqa: ANN001
        return "На фото — бриф клиента"


class FakeTranscriber:
    async def transcribe(self, data, **kwargs):  # noqa: ANN001
        return "Сделай КП для стоматологии"


def _settings(**overrides) -> Settings:
    base = dict(
        openrouter_api_key="test-key",
        vision_enabled=True,
        transcription_enabled=True,
        attachment_max_chars=5000,
    )
    base.update(overrides)
    return Settings(**base)


@pytest.mark.asyncio
async def test_stage7_photo_vision_ingest() -> None:
    gateway = FakeVisionGateway()
    ingestor = MediaIngestor(
        InMemoryTelegramSender(),
        gateway=gateway,
        transcriber=FakeTranscriber(),
        settings=_settings(),
    )
    result = await ingestor.ingest(
        [InboundMedia(kind="photo", file_id="P1", filename="brief.jpg", mime_type="image/jpeg")],
        user_input="Что на фото?",
        payloads={"P1": b"fake-image"},
    )
    assert result.processed is True
    assert "бриф" in result.context["attached_images"][0]["description"].lower()


@pytest.mark.asyncio
async def test_stage7_photo_recreate_uses_document_vision_prompt() -> None:
    class CapturingGateway(FakeVisionGateway):
        async def vision(self, prompt, images, **kwargs):  # noqa: ANN001
            self.last_prompt = prompt
            return (
                "Заголовок: Коммерческое предложение\n"
                "1. О компании\nТекст раздела.\n"
                "2. Услуги\nСписок услуг.\n"
            )

    gateway = CapturingGateway()
    ingestor = MediaIngestor(
        InMemoryTelegramSender(),
        gateway=gateway,
        transcriber=FakeTranscriber(),
        settings=_settings(),
    )
    result = await ingestor.ingest(
        [InboundMedia(kind="photo", file_id="P1", filename="doc.jpg", mime_type="image/jpeg")],
        user_input="Сделай такой же документ пришли мне вордом",
        payloads={"P1": b"fake-image"},
    )
    assert "DOCX" in gateway.last_prompt or "секц" in gateway.last_prompt.lower() or "расшифровка" in gateway.last_prompt.lower()
    assert result.context["attached_images"][0]["description"].startswith("Заголовок")


@pytest.mark.asyncio
async def test_stage7_voice_transcription_ingest() -> None:
    ingestor = MediaIngestor(
        InMemoryTelegramSender(),
        gateway=FakeVisionGateway(),
        transcriber=FakeTranscriber(),
        settings=_settings(),
    )
    result = await ingestor.ingest(
        [InboundMedia(kind="voice", file_id="V1", filename="voice.ogg", mime_type="audio/ogg")],
        user_input="",
        payloads={"V1": b"fake-audio"},
    )
    assert result.processed is True
    assert "стоматолог" in result.context["attached_transcripts"][0]["transcript"].lower()


@pytest.mark.asyncio
async def test_stage7_document_attachment_ingest() -> None:
    ingestor = MediaIngestor(
        InMemoryTelegramSender(),
        file_processor=FakeFileProcessor(),
        transcriber=FakeTranscriber(),
        settings=_settings(),
    )
    result = await ingestor.ingest(
        [InboundMedia(kind="document", file_id="D1", filename="brief.pdf", mime_type="application/pdf")],
        user_input="Проанализируй",
        payloads={"D1": b"%PDF"},
    )
    assert result.context["attached_documents"][0]["text"] == "Extracted from brief.pdf"


@pytest.mark.asyncio
async def test_stage7_health_checks_disabled_when_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.health.get_settings",
        lambda: _settings(vision_enabled=False, transcription_enabled=False),
    )
    vision_status, _ = check_vision()
    whisper_status, _ = await check_whisper()
    assert vision_status == "disabled"
    assert whisper_status == "disabled"


def test_stage7_reviewer_gets_document_excerpt() -> None:
    ast = {
        "root": {
            "node_type": "document",
            "content": "КП",
            "children": [
                {"node_type": "paragraph", "content": "Клиника получает заявки.", "children": []},
            ],
        }
    }
    excerpt = document_excerpt(ast)
    message = build_reviewer_user_message(
        {
            "user_goal": "КП",
            "document_ast": ast,
            "document_excerpt": excerpt,
            "decision": {},
            "understanding": {},
            "execution_context": {},
        }
    )
    assert "Клиника получает заявки" in message
    assert "Document text excerpt:" in message
