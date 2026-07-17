"""Stage 5: memory persist, expertise, fuzzy client, compounding observation."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.clients.resolver import _project_name_for_task
from app.context.providers.exemplar_provider import ExemplarContextProvider
from app.core.config import Settings
from app.knowledge.manager import KnowledgeManager
from app.learning.policies.learning_policy import LearningPolicy
from app.memory.manager import create_memory_manager
from app.memory.models import MemoryItem, MemorySearchQuery, MemoryType
from app.memory.persist_candidates import persist_memory_candidates
from app.memory.long_term.postgres_memory import InMemoryLongTermMemory
from app.memory.semantic.qdrant_memory import InMemorySemanticMemory
from app.memory.short_term.redis_memory import InMemoryShortTermMemory
from app.observability.compounding import CompoundingObserver, get_compounding_observer
from app.revision.accept import persist_accepted_revision
from app.schemas.client import ClientCreate
from tests.test_business_client_resolver import InMemoryClientRepository


@pytest.fixture
def settings() -> Settings:
    return Settings(memory_enabled=True, skills_enabled=True)


@pytest.fixture
def memory_manager(settings: Settings):
    return create_memory_manager(
        short_term=InMemoryShortTermMemory(ttl=settings.redis_memory_ttl),
        long_term=InMemoryLongTermMemory(),
        semantic=InMemorySemanticMemory(),
        settings=settings,
    )


@pytest.mark.asyncio
async def test_persist_memory_candidates(memory_manager) -> None:
    client_id = uuid4()
    state = {
        "memory_candidates": [
            MemoryItem(
                type=MemoryType.FACT,
                content="Клиент предпочитает короткий КП",
                importance=0.7,
                source="revision",
            ).model_dump(mode="json")
        ]
    }
    saved = await persist_memory_candidates(
        memory_manager=memory_manager,
        state=state,
        client_id=client_id,
    )
    assert len(saved) == 1
    recalled = await memory_manager.recall(
        MemorySearchQuery(client_id=client_id, memory_types=[MemoryType.FACT], limit=10)
    )
    assert any("короткий КП" in item.content for item in recalled)


@pytest.mark.asyncio
async def test_accept_persists_expertise_exemplar_and_memory(memory_manager, settings) -> None:
    km = KnowledgeManager()
    client_id = uuid4()
    get_compounding_observer().clear()
    state = {
        "user_input": "Сделай КП для стоматологии",
        "understanding": {"goal": "КП для стоматологической клиники"},
        "revision_count": 2,
        "metadata": {"user_feedback": "всегда делай структуру: боли, решение, кейсы"},
        "revision_request": {
            "user_feedback": "всегда делай структуру: боли, решение, кейсы",
            "metadata": {"revision_intents": ["structure"]},
        },
        "revision_result": {
            "summary": "Усилил структуру",
            "changes_applied": ["Добавил блок кейсов"],
            "metadata": {"version_number": 2},
        },
        "memory_candidates": [
            {
                "type": "PREFERENCE",
                "content": "Для стоматологий в КП нужен блок кейсов",
                "importance": 0.8,
                "source": "revision",
                "metadata": {"kind": "revision_preference"},
            }
        ],
        "document_ast": {
            "root": {
                "node_type": "document",
                "content": "КП",
                "children": [
                    {"node_type": "heading", "content": "Боли клиента", "children": []},
                    {"node_type": "heading", "content": "Решение", "children": []},
                    {"node_type": "heading", "content": "Кейсы", "children": []},
                    {
                        "node_type": "paragraph",
                        "content": "Клиника получает стабильный поток заявок.",
                        "children": [],
                    },
                ],
            }
        },
    }
    saved = await persist_accepted_revision(
        knowledge_manager=km,
        memory_manager=memory_manager,
        learning_manager=None,
        state=state,
        client_id=client_id,
    )
    categories = {item.category for item in saved}
    assert "exemplar_candidate" in categories
    assert "agency_expertise" in categories
    assert "revision_preference" in categories
    exemplar = next(i for i in saved if i.category == "exemplar_candidate")
    assert exemplar.metadata.get("niche") == "стоматология"
    assert "Кейсы" in (exemplar.content or "")
    assert get_compounding_observer().average_rounds(document_type="commercial_proposal") == 2.0

    provider = ExemplarContextProvider(knowledge_manager=km, limit=3)
    from app.context.models import ContextRequest

    fragment = await provider.fetch(
        ContextRequest(user_input="Сделай КП для стоматологии", client_id=client_id)
    )
    assert fragment.get("exemplar_context")
    assert any("стоматолог" in str(x.get("niche") or "").lower() or "Кейсы" in str(x.get("text") or "")
               for x in fragment["exemplar_context"])


@pytest.mark.asyncio
async def test_fuzzy_client_resolve() -> None:
    clients = InMemoryClientRepository()
    await clients.create(
        ClientCreate(name="Яндекс", description="biz", metadata={"type": "business", "source": "chat"})
    )
    found = await clients.find_by_name("янде")
    assert found is not None
    assert found.name == "Яндекс"


def test_project_name_for_kp() -> None:
    assert _project_name_for_task("Acme", "Сделай КП для Acme") == "Acme — КП"


def test_learning_policy_detects_structure_markers() -> None:
    policy = LearningPolicy()
    assert policy.looks_like_preference("Для строительных компаний лучше такая структура КП")


def test_compounding_observer_averages() -> None:
    observer = CompoundingObserver()
    observer.record(revision_count=3, document_type="commercial_proposal", niche="строительство")
    observer.record(revision_count=1, document_type="commercial_proposal", niche="строительство")
    assert observer.average_rounds(document_type="commercial_proposal", niche="строительство") == 2.0
