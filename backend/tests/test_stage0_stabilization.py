"""Stage 0: fail-honest LLM errors, local replies; Stage 7 media routing."""

from __future__ import annotations

import pytest

from app.adapters.telegram.conversation_store import TelegramConversationStore
from app.adapters.telegram.dispatcher import TelegramDispatcher
from app.adapters.telegram.local_replies import maybe_local_reply
from app.adapters.telegram.models import TelegramExecutionRequest
from app.adapters.telegram.presenter import format_error_message, format_progress_header
from app.adapters.telegram.sender import InMemoryTelegramSender
from app.adapters.telegram.session import TelegramSessionManager
from app.adapters.telegram.status_copy import UNSUPPORTED_MEDIA_DECLINED, format_llm_unavailable
from app.llm.exceptions import LLMInsufficientCreditsError
from app.workspace.manager import WorkspaceManager
from app.workspace.repositories.workspace_repository import InMemoryWorkspaceRepository
from app.workspace.service import WorkspaceService
from tests.test_telegram_product_ux import StreamableFakeRuntime, build_flow


@pytest.mark.asyncio
async def test_local_greeting_reply() -> None:
    text = await maybe_local_reply("Привет")
    assert text is not None
    assert "привет" in text.casefold()


def test_progress_header_is_human() -> None:
    assert format_progress_header() == "Работаю над задачей…"
    assert "анализирует" not in format_progress_header().lower()


def test_capability_error_is_honest() -> None:
    text = format_error_message("No skill registered for capability=vision")
    assert "навык" in text.lower() or "умею" in text.lower() or "подключён" in text.lower()
    assert "vision" not in text.lower()


def test_llm_unavailable_copy_for_credits() -> None:
    text = format_llm_unavailable(LLMInsufficientCreditsError("402"))
    assert "кредит" in text.lower()


@pytest.mark.asyncio
async def test_classify_llm_failure_notifies_user() -> None:
    class BoomExecutive:
        async def analyze(self, state):
            raise LLMInsufficientCreditsError("OpenRouter insufficient credits (402)")

    workspace_service = WorkspaceService(WorkspaceManager(InMemoryWorkspaceRepository()))
    session_manager = TelegramSessionManager(workspace_service=workspace_service)
    sender = InMemoryTelegramSender()
    store = TelegramConversationStore()
    runtime = StreamableFakeRuntime(final_state={"execution_id": "x", "status": "completed"})
    flow = build_flow(runtime, session_manager, sender, store, continuation=None)
    flow._executive_agent = BoomExecutive()  # type: ignore[assignment]

    result = await flow.handle_message(
        TelegramExecutionRequest(
            user_input="Что умеешь?",
            telegram_user_id=1,
            telegram_chat_id=2,
            telegram_message_id=3,
        )
    )

    assert result["status"] == "failed"
    assert result["intent"] == "llm_unavailable"
    assert "кредит" in sender.sent[-1]["text"].lower()
    assert runtime.calls == []


@pytest.mark.asyncio
async def test_photo_is_routed_to_product_flow() -> None:
    sender = InMemoryTelegramSender()
    seen: list = []

    class StubFlow:
        _sender = sender

        async def handle_callback(self, *_a, **_k):
            raise AssertionError("callback unexpected")

        async def handle_message(self, request, *_a, **_k):
            seen.append(request)
            return {"status": "ok", "intent": "media"}

    dispatcher = TelegramDispatcher(handler=None, product_flow=StubFlow(), sender=sender)  # type: ignore[arg-type]
    result = await dispatcher.dispatch(
        {
            "update_id": 1,
            "message": {
                "message_id": 10,
                "date": 1,
                "chat": {"id": 99, "type": "private"},
                "from": {"id": 7, "is_bot": False},
                "photo": [{"file_id": "abc", "width": 100, "height": 100}],
            },
        }
    )
    assert result is not None
    assert result["status"] == "ok"
    assert len(seen) == 1
    assert seen[0].media[0].kind == "photo"


@pytest.mark.asyncio
async def test_voice_is_routed_to_product_flow() -> None:
    sender = InMemoryTelegramSender()
    seen: list = []

    class StubFlow:
        _sender = sender

        async def handle_message(self, request, *_a, **_k):
            seen.append(request)
            return {"status": "ok", "intent": "media"}

    dispatcher = TelegramDispatcher(handler=None, product_flow=StubFlow(), sender=sender)  # type: ignore[arg-type]
    result = await dispatcher.dispatch(
        {
            "update_id": 2,
            "message": {
                "message_id": 11,
                "date": 1,
                "chat": {"id": 99, "type": "private"},
                "from": {"id": 7, "is_bot": False},
                "voice": {"file_id": "v1", "duration": 3},
            },
        }
    )
    assert result is not None
    assert result["status"] == "ok"
    assert seen[0].media[0].kind == "voice"


@pytest.mark.asyncio
async def test_sticker_is_still_declined() -> None:
    sender = InMemoryTelegramSender()

    class StubFlow:
        _sender = sender

        async def handle_message(self, *_a, **_k):
            raise AssertionError("message unexpected for sticker")

    dispatcher = TelegramDispatcher(handler=None, product_flow=StubFlow(), sender=sender)  # type: ignore[arg-type]
    result = await dispatcher.dispatch(
        {
            "update_id": 3,
            "message": {
                "message_id": 12,
                "date": 1,
                "chat": {"id": 99, "type": "private"},
                "from": {"id": 7, "is_bot": False},
                "sticker": {"file_id": "s1"},
            },
        }
    )
    assert result is not None
    assert result["status"] == "declined"
    assert result["reply"] == UNSUPPORTED_MEDIA_DECLINED
