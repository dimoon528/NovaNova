"""Stage 2: Revision Loop — intent, multi-round, accept → knowledge, UX summary."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.adapters.telegram.keyboard import revision_keyboard
from app.adapters.telegram.presenter import format_accept_message, format_revision_changes
from app.core.config import Settings
from app.knowledge.manager import KnowledgeManager
from app.revision.accept import persist_accepted_revision
from app.revision.agent import RevisionAgent
from app.revision.manager import RevisionManager
from app.revision.models import RevisionRequest, RevisionStatus
from app.revision.parsers.feedback_parser import classify_revision_intent, parse_user_feedback
from app.revision.policies.revision_policy import can_auto_revise, can_user_revise
from app.schemas.artifact import ArtifactUploadRequest
from tests.llm_fixtures import mock_gateway, revision_json


@pytest.fixture
def settings() -> Settings:
    return Settings(skills_enabled=True)


def test_revision_intent_classification() -> None:
    intent = classify_revision_intent("Сделай короче и больше про выгоды, без воды")
    assert "volume" in intent.categories
    assert "facts" in intent.categories or any("выгод" in s.lower() for s in intent.suggestions)


def test_user_vs_auto_revision_policy() -> None:
    assert can_auto_revise(0) is True
    assert can_auto_revise(1) is False
    assert can_user_revise(1) is True
    assert can_user_revise(9) is True
    assert can_user_revise(10) is False


def test_revision_keyboard_has_accept() -> None:
    kb = revision_keyboard()
    texts = [btn["text"] for row in kb["inline_keyboard"] for btn in row]
    callbacks = [btn["callback_data"] for row in kb["inline_keyboard"] for btn in row]
    assert any("Принять" in t for t in texts)
    assert "tg:accept" in callbacks
    assert "tg:revise" in callbacks


def test_format_revision_changes_human() -> None:
    text = format_revision_changes(
        {
            "revision_result": {
                "summary": "Сжал текст и усилил блок выгод",
                "changes_applied": ["Убрал воду", "Добавил выгоды"],
                "metadata": {"version_number": 2},
            }
        }
    )
    assert text is not None
    assert "v2" in text
    assert "Убрал воду" in text
    assert "Quality score" not in text


@pytest.mark.asyncio
async def test_user_driven_revision_not_blocked_by_auto_limit(settings) -> None:
    gateway, _ = mock_gateway(settings, revision_json())
    manager = RevisionManager(RevisionAgent(gateway))
    # Auto path would block at count=1; user path must still apply
    request = RevisionRequest(
        revision_count=1,
        user_feedback="Сделай короче",
        suggested_changes=parse_user_feedback("Сделай короче"),
    )
    result = await manager.apply_revision(
        request,
        document_ast={
            "root": {
                "node_type": "document",
                "content": "Doc",
                "attributes": {},
                "children": [
                    {
                        "node_type": "paragraph",
                        "content": "Длинный текст про всё подряд.",
                        "attributes": {},
                        "children": [],
                    }
                ],
            },
            "node_count": 2,
        },
        user_driven=True,
    )
    assert result.status == RevisionStatus.COMPLETED


@pytest.mark.asyncio
async def test_accept_persists_knowledge_and_exemplar() -> None:
    km = KnowledgeManager()
    client_id = uuid4()
    artifact_id = uuid4()
    state = {
        "user_input": "Сделай КП для клиента",
        "understanding": {"goal": "Сделай КП для клиента"},
        "metadata": {"user_feedback": "короче и больше про выгоды", "client_id": str(client_id)},
        "revision_request": {
            "user_feedback": "короче и больше про выгоды",
            "metadata": {"revision_intents": ["volume", "facts"]},
        },
        "revision_result": {
            "artifact_id": str(artifact_id),
            "summary": "Сжал текст",
            "changes_applied": ["Убрал воду"],
            "metadata": {"version_number": 3},
        },
        "document_ast": {
            "root": {
                "node_type": "document",
                "content": "КП",
                "children": [
                    {"node_type": "heading", "content": "Выгоды", "children": []},
                    {
                        "node_type": "paragraph",
                        "content": "Клиент получает предсказуемый поток заявок.",
                        "children": [],
                    },
                ],
            }
        },
    }
    saved = await persist_accepted_revision(
        knowledge_manager=km,
        state=state,
        client_id=client_id,
    )
    assert len(saved) >= 2
    categories = {item.category for item in saved}
    assert "revision_preference" in categories
    assert "exemplar_candidate" in categories
    assert "Принял" in format_accept_message()


@pytest.mark.asyncio
async def test_user_revision_creates_version(settings, artifact_service) -> None:
    client_id, project_id = uuid4(), uuid4()
    uploaded = await artifact_service.upload_artifact(
        ArtifactUploadRequest(
            client_id=client_id,
            project_id=project_id,
            name="kp.docx",
            artifact_type="generated_document",
            metadata={},
        ),
        file_data=b"v1-bytes",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    gateway, _ = mock_gateway(settings, revision_json(title="Revised KP"))
    manager = RevisionManager(RevisionAgent(gateway), artifact_service=artifact_service)
    request = RevisionRequest(
        source_artifact_id=uploaded.id,
        user_feedback="Сделай короче",
        revision_count=1,
    )
    result = await manager.apply_revision(
        request,
        document_ast={
            "root": {
                "node_type": "document",
                "content": "КП",
                "attributes": {},
                "children": [
                    {
                        "node_type": "paragraph",
                        "content": "Текст",
                        "attributes": {},
                        "children": [],
                    }
                ],
            },
            "node_count": 2,
        },
        client_id=client_id,
        project_id=project_id,
        user_driven=True,
    )
    assert result.status == RevisionStatus.COMPLETED
    assert result.version_id is not None
    version_number = (result.metadata or {}).get("version_number") or (
        ((result.metadata or {}).get("render_result") or {}).get("metadata") or {}
    ).get("version_number")
    assert version_number == 2
