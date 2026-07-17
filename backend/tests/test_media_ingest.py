from __future__ import annotations

import pytest

from app.adapters.telegram.media import MediaIngestor
from app.adapters.telegram.models import InboundMedia
from app.adapters.telegram.sender import InMemoryTelegramSender
from app.core.config import Settings
from app.file_processing.models import ExtractedContent


class FakeFileProcessor:
    def __init__(self, text: str = "Extracted brief text") -> None:
        self._text = text
        self.calls: list[str] = []

    def process_bytes(self, data: bytes, filename: str, mime_type: str | None = None) -> ExtractedContent:
        self.calls.append(filename)
        return ExtractedContent(text=self._text, pages=2)


class FakeVisionGateway:
    def __init__(self, description: str = "На фото — логотип бренда") -> None:
        self._description = description
        self.calls: list[str] = []

    async def vision(self, prompt, images, **kwargs):  # noqa: ANN001
        self.calls.append(prompt)
        return self._description


class FakeTranscriber:
    def __init__(self, transcript: str | None) -> None:
        self._transcript = transcript

    async def transcribe(self, data, **kwargs):  # noqa: ANN001
        return self._transcript


def _settings(**overrides) -> Settings:
    base = dict(openrouter_api_key="k", vision_enabled=True, attachment_max_chars=5000)
    base.update(overrides)
    return Settings(**base)


@pytest.mark.asyncio
async def test_ingest_document_extracts_text() -> None:
    sender = InMemoryTelegramSender()
    sender.downloads["DOC"] = b"%PDF-fake"
    ingestor = MediaIngestor(
        sender,
        file_processor=FakeFileProcessor("Brief: launch campaign"),
        transcriber=FakeTranscriber(None),
        settings=_settings(),
    )

    result = await ingestor.ingest(
        [InboundMedia(kind="document", file_id="DOC", filename="brief.pdf", mime_type="application/pdf")],
        user_input="Проанализируй бриф",
    )

    assert result.processed is True
    assert result.context["attached_documents"][0]["text"] == "Brief: launch campaign"
    assert result.context["attached_documents"][0]["title"] == "brief.pdf"


@pytest.mark.asyncio
async def test_ingest_image_uses_vision() -> None:
    sender = InMemoryTelegramSender()
    sender.downloads["IMG"] = b"\xff\xd8\xff"
    vision = FakeVisionGateway("Синий логотип на белом фоне")
    ingestor = MediaIngestor(
        sender,
        file_processor=FakeFileProcessor(),
        gateway=vision,
        transcriber=FakeTranscriber(None),
        settings=_settings(),
    )

    result = await ingestor.ingest(
        [InboundMedia(kind="photo", file_id="IMG", mime_type="image/jpeg")],
        user_input="Что на картинке?",
    )

    assert vision.calls == ["Что на картинке?"]
    assert result.context["attached_images"][0]["description"] == "Синий логотип на белом фоне"


@pytest.mark.asyncio
async def test_ingest_audio_transcribes() -> None:
    sender = InMemoryTelegramSender()
    sender.downloads["V"] = b"OggS-fake"
    ingestor = MediaIngestor(
        sender,
        file_processor=FakeFileProcessor(),
        transcriber=FakeTranscriber("Клиент попросил КП до пятницы"),
        settings=_settings(),
    )

    result = await ingestor.ingest(
        [InboundMedia(kind="voice", file_id="V", mime_type="audio/ogg", duration=12)],
        user_input="Расшифруй",
    )

    assert result.context["attached_transcripts"][0]["transcript"] == "Клиент попросил КП до пятницы"


async def test_ingest_document_extracts_style_profile() -> None:
    from docx import Document
    from docx.shared import Pt, RGBColor
    from io import BytesIO

    from app.file_processing.processor import FileProcessor

    document = Document()
    heading = document.add_paragraph("Заголовок")
    heading.style = "Heading 1"
    for run in heading.runs:
        run.font.name = "Georgia"
        run.font.size = Pt(18)
        run.font.color.rgb = RGBColor(0x1A, 0x45, 0x8A)
    body = document.add_paragraph("Текст тела документа")
    for run in body.runs:
        run.font.name = "Calibri"
        run.font.size = Pt(11)
    buf = BytesIO()
    document.save(buf)
    data = buf.getvalue()

    sender = InMemoryTelegramSender()
    sender.downloads["DOC"] = data
    ingestor = MediaIngestor(
        sender,
        file_processor=FileProcessor(),
        transcriber=FakeTranscriber(None),
        settings=_settings(),
    )

    result = await ingestor.ingest(
        [
            InboundMedia(
                kind="document",
                file_id="DOC",
                filename="sample.docx",
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        ],
        user_input="Сделай такой же документ под Яндекс",
    )

    assert result.context["source_brand_profile"] is not None
    typography = result.context["attached_documents"][0]["brand_profile"]["typography"]
    assert typography.get("body_font") == "Calibri"
    assert typography.get("heading_font") == "Georgia"
    assert typography.get("body_size") == 11.0
    assert typography.get("heading_size") == 18.0
    assert "Оформление" in " ".join(result.notes)


@pytest.mark.asyncio
async def test_ingest_bytes_via_payloads_without_downloader() -> None:
    vision = FakeVisionGateway("Скан договора")
    ingestor = MediaIngestor(
        None,
        file_processor=FakeFileProcessor(),
        gateway=vision,
        transcriber=FakeTranscriber(None),
        settings=_settings(),
    )
    result = await ingestor.ingest(
        [InboundMedia(kind="photo", file_id="upload-image", mime_type="image/jpeg")],
        user_input="Опиши",
        payloads={"upload-image": b"\xff\xd8\xff"},
    )
    assert result.processed is True
    assert "Скан договора" in result.context["attached_images"][0]["description"]


@pytest.mark.asyncio
async def test_flow_promotes_voice_transcript_to_user_input() -> None:
    from app.adapters.telegram.conversation_store import TelegramConversationStore
    from app.adapters.telegram.flow import TelegramProductFlow
    from app.adapters.telegram.mapper import VOICE_INPUT_PLACEHOLDER
    from app.adapters.telegram.models import TelegramExecutionRequest
    from app.adapters.telegram.session import TelegramSessionManager
    from app.adapters.telegram.status_copy import VOICE_LISTENING
    from app.workspace.manager import WorkspaceManager
    from app.workspace.repositories.workspace_repository import InMemoryWorkspaceRepository
    from app.workspace.service import WorkspaceService

    class _Runtime:
        pass

    sender = InMemoryTelegramSender()
    sender.downloads["V"] = b"OggS-fake"
    sessions = TelegramSessionManager(
        workspace_service=WorkspaceService(WorkspaceManager(InMemoryWorkspaceRepository()))
    )
    ingestor = MediaIngestor(
        sender,
        file_processor=FakeFileProcessor(),
        transcriber=FakeTranscriber("какая погода в Волгограде"),
        settings=_settings(),
    )
    flow = TelegramProductFlow(
        runtime=_Runtime(),  # type: ignore[arg-type]
        session_manager=sessions,
        sender=sender,
        conversation_store=TelegramConversationStore(),
        media_ingestor=ingestor,
    )
    request = TelegramExecutionRequest(
        user_input=VOICE_INPUT_PLACEHOLDER,
        telegram_user_id=1,
        telegram_chat_id=1,
        telegram_message_id=9,
        media=[InboundMedia(kind="voice", file_id="V", mime_type="audio/ogg")],
    )
    updated = await flow._ingest_media(request)
    assert updated.user_input == "какая погода в Волгограде"
    assert sender.sent[0]["text"] == VOICE_LISTENING
    assert "attached_transcripts" in updated.context


@pytest.mark.asyncio
async def test_flow_marks_voice_transcription_failure() -> None:
    from app.adapters.telegram.conversation_store import TelegramConversationStore
    from app.adapters.telegram.flow import TelegramProductFlow
    from app.adapters.telegram.mapper import VOICE_INPUT_PLACEHOLDER
    from app.adapters.telegram.models import TelegramExecutionRequest
    from app.adapters.telegram.session import TelegramSessionManager
    from app.workspace.manager import WorkspaceManager
    from app.workspace.repositories.workspace_repository import InMemoryWorkspaceRepository
    from app.workspace.service import WorkspaceService

    class _Runtime:
        pass

    sender = InMemoryTelegramSender()
    sender.downloads["V"] = b"OggS-fake"
    sessions = TelegramSessionManager(
        workspace_service=WorkspaceService(WorkspaceManager(InMemoryWorkspaceRepository()))
    )
    ingestor = MediaIngestor(
        sender,
        file_processor=FakeFileProcessor(),
        transcriber=FakeTranscriber(None),
        settings=_settings(),
    )
    flow = TelegramProductFlow(
        runtime=_Runtime(),  # type: ignore[arg-type]
        session_manager=sessions,
        sender=sender,
        conversation_store=TelegramConversationStore(),
        media_ingestor=ingestor,
    )
    request = TelegramExecutionRequest(
        user_input=VOICE_INPUT_PLACEHOLDER,
        telegram_user_id=1,
        telegram_chat_id=1,
        telegram_message_id=9,
        media=[InboundMedia(kind="voice", file_id="V", mime_type="audio/ogg")],
    )
    updated = await flow._ingest_media(request)
    assert updated.user_input == VOICE_INPUT_PLACEHOLDER
    assert updated.context.get("voice_transcription_failed") is True
