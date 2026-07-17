"""Persist accepted revision outcomes into Knowledge / Memory / Learning / exemplars."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from app.document_intelligence.ast.excerpt import document_excerpt
from app.knowledge.manager import KnowledgeManager
from app.knowledge.models import KnowledgeItem
from app.learning.manager import LearningManager
from app.learning.models import LearningSource
from app.memory.manager import MemoryManager
from app.memory.persist_candidates import persist_memory_candidates
from app.observability.compounding import get_compounding_observer

logger = logging.getLogger(__name__)


async def persist_accepted_revision(
    *,
    knowledge_manager: KnowledgeManager | None,
    state: dict[str, Any],
    client_id: UUID | None = None,
    project_id: UUID | None = None,
    memory_manager: MemoryManager | None = None,
    learning_manager: LearningManager | None = None,
) -> list[KnowledgeItem]:
    """Write accepted version prefs + exemplar + memory/learning. Never touches Decision/routing."""
    saved: list[KnowledgeItem] = []
    revision = state.get("revision_result") or {}
    render = state.get("render_result") or {}
    artifact_id = _to_uuid(revision.get("artifact_id") or render.get("artifact_id"))
    version_number = (
        (revision.get("metadata") or {}).get("version_number")
        or (render.get("metadata") or {}).get("version_number")
    )
    user_goal = (
        (state.get("understanding") or {}).get("goal")
        or (state.get("execution_context") or {}).get("user_input")
        or state.get("user_input")
        or "document"
    )
    feedback = (state.get("metadata") or {}).get("user_feedback") or (
        (state.get("revision_request") or {}).get("user_feedback")
    )
    summary = revision.get("summary") or ""
    changes = list(revision.get("changes_applied") or [])
    intents = ((state.get("revision_request") or {}).get("metadata") or {}).get("revision_intents") or []
    doc_type = _infer_doc_type(str(user_goal))
    niche = _infer_niche(state, str(user_goal))
    structure = _structure_hint(state.get("document_ast"))
    excerpt = document_excerpt(state.get("document_ast") if isinstance(state.get("document_ast"), dict) else None)

    if knowledge_manager is not None and feedback:
        item = KnowledgeItem(
            client_id=client_id,
            title="Предпочтение по правкам документа",
            category="revision_preference",
            content=f"Пользователь просил: {str(feedback)[:500]}",
            confidence=0.7,
            source_artifact_id=artifact_id,
            metadata={
                "kind": "revision_preference",
                "intents": intents,
                "document_type": doc_type,
                "niche": niche,
                "project_id": str(project_id) if project_id else None,
            },
        )
        saved.append(await knowledge_manager.add(item))

    if knowledge_manager is not None:
        exemplar = KnowledgeItem(
            client_id=client_id,
            title=f"Принятая версия: {str(user_goal)[:80]}",
            category="exemplar_candidate",
            content=excerpt or summary or "Принятая версия документа после ревизии",
            confidence=0.75,
            source_artifact_id=artifact_id,
            metadata={
                "kind": "exemplar_candidate",
                "document_type": doc_type,
                "niche": niche,
                "version_number": version_number,
                "changes_applied": changes[:8],
                "summary": summary,
                "project_id": str(project_id) if project_id else None,
                "structure_hint": structure,
            },
        )
        saved.append(await knowledge_manager.add(exemplar))

        if structure or niche:
            expertise = KnowledgeItem(
                client_id=client_id,
                title=f"Expertise: {niche or doc_type}",
                category="agency_expertise",
                content=_expertise_content(
                    doc_type=doc_type,
                    niche=niche,
                    structure=structure,
                    feedback=str(feedback) if feedback else None,
                    changes=changes,
                ),
                confidence=0.7,
                source_artifact_id=artifact_id,
                metadata={
                    "kind": "agency_expertise",
                    "document_type": doc_type,
                    "niche": niche,
                    "structure_hint": structure,
                    "project_id": str(project_id) if project_id else None,
                },
            )
            saved.append(await knowledge_manager.add(expertise))

    await persist_memory_candidates(
        memory_manager=memory_manager,
        state=state,
        client_id=client_id,
        project_id=project_id,
    )

    if learning_manager is not None:
        await _learn_from_accept(
            learning_manager,
            state=state,
            feedback=str(feedback) if feedback else None,
            client_id=client_id,
            project_id=project_id,
            doc_type=doc_type,
            niche=niche,
            structure=structure,
            changes=changes,
        )

    get_compounding_observer().record(
        revision_count=int(state.get("revision_count") or 0),
        document_type=doc_type,
        niche=niche,
        client_id=client_id,
    )

    logger.info(
        "accepted revision persisted | client_id=%s items=%d artifact_id=%s niche=%s",
        client_id,
        len(saved),
        artifact_id,
        niche,
    )
    return saved


async def _learn_from_accept(
    learning_manager: LearningManager,
    *,
    state: dict[str, Any],
    feedback: str | None,
    client_id: UUID | None,
    project_id: UUID | None,
    doc_type: str,
    niche: str | None,
    structure: list[str],
    changes: list[Any],
) -> None:
    context = {
        "document_type": doc_type,
        "niche": niche,
        "structure_hint": structure,
        "changes_applied": changes[:8],
        "goal": (state.get("understanding") or {}).get("goal"),
    }
    signals: list[tuple[str, LearningSource, bool]] = []
    if feedback:
        signals.append((feedback, LearningSource.REVISION_REQUEST, False))
    if structure:
        niche_label = niche or "этой ниши"
        signals.append(
            (
                (
                    f"Для {niche_label} в документах типа {doc_type} "
                    f"хорошо работает структура: {', '.join(structure[:8])}."
                ),
                LearningSource.EXPLICIT_PREFERENCE,
                True,
            )
        )
    for text, source, force in signals:
        try:
            await learning_manager.learn(
                text,
                source=source,
                client_id=client_id,
                project_id=project_id,
                context=context,
                force=force,
            )
        except Exception as exc:
            logger.warning("accept learning failed | error=%s", exc)


def _expertise_content(
    *,
    doc_type: str,
    niche: str | None,
    structure: list[str],
    feedback: str | None,
    changes: list[Any],
) -> str:
    parts = [
        f"Тип документа: {doc_type}.",
    ]
    if niche:
        parts.append(f"Ниша/отрасль: {niche}.")
    if structure:
        parts.append(f"Удачная структура: {'; '.join(structure[:10])}.")
    if feedback:
        parts.append(f"Учтённые правки: {feedback[:400]}.")
    if changes:
        parts.append("Применённые изменения: " + "; ".join(str(c) for c in changes[:6]) + ".")
    return " ".join(parts)


def _structure_hint(document_ast: Any) -> list[str]:
    if not isinstance(document_ast, dict):
        return []
    root = document_ast.get("root") or document_ast
    hints: list[str] = []
    for child in (root.get("children") or [])[:12]:
        if not isinstance(child, dict):
            continue
        title = child.get("content") or child.get("node_type")
        if title:
            hints.append(str(title)[:120])
    return hints


def _infer_doc_type(goal: str) -> str:
    lowered = goal.lower()
    if any(x in lowered for x in ("кп", "коммерческ", "proposal")):
        return "commercial_proposal"
    if any(x in lowered for x in ("презентац", "pptx")):
        return "presentation"
    if any(x in lowered for x in ("стратег",)):
        return "strategy"
    if any(x in lowered for x in ("отчет", "отчёт", "report")):
        return "report"
    return "document"


def _infer_niche(state: dict[str, Any], goal: str) -> str | None:
    metadata = state.get("metadata") or {}
    if metadata.get("niche"):
        return str(metadata["niche"])
    client_ctx = (state.get("execution_context") or {}).get("client_context") or {}
    if isinstance(client_ctx, dict):
        for key in ("industry", "niche", "segment", "vertical"):
            if client_ctx.get(key):
                return str(client_ctx[key])
        if client_ctx.get("description"):
            return _niche_from_text(str(client_ctx["description"]))
    return _niche_from_text(goal)


def _niche_from_text(text: str) -> str | None:
    lowered = text.lower()
    niches = (
        ("строител", "строительство"),
        ("стоматолог", "стоматология"),
        ("медицин", "медицина"),
        ("недвижим", "недвижимость"),
        ("образован", "образование"),
        ("it", "IT"),
        ("айти", "IT"),
        ("ресторан", "HoReCa"),
        ("ритейл", "ритейл"),
        ("retail", "ритейл"),
        ("финтех", "финтех"),
        ("банк", "финансы"),
        ("логистик", "логистика"),
    )
    for needle, label in niches:
        if needle in lowered:
            return label
    return None


def _to_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None
