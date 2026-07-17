"""Persist memory_candidates from agent state into MemoryManager."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from app.memory.manager import MemoryManager, MemoryRetentionError
from app.memory.models import MemoryItem, MemoryType

logger = logging.getLogger(__name__)


async def persist_memory_candidates(
    *,
    memory_manager: MemoryManager | None,
    state: dict[str, Any],
    client_id: UUID | None = None,
    project_id: UUID | None = None,
    session_id: str | None = None,
) -> list[MemoryItem]:
    """Save memory_candidates from state. Never touches Decision / routing."""
    if memory_manager is None or not memory_manager.enabled:
        return []

    raw_items = list(state.get("memory_candidates") or [])
    if not raw_items:
        return []

    saved: list[MemoryItem] = []
    for raw in raw_items:
        item = _coerce_memory_item(
            raw,
            client_id=client_id,
            project_id=project_id,
            session_id=session_id or (state.get("metadata") or {}).get("session_id"),
        )
        if item is None:
            continue
        try:
            saved.append(await memory_manager.remember(item))
        except MemoryRetentionError:
            logger.debug("memory candidate rejected by retention | type=%s", item.type)
        except Exception as exc:
            logger.warning("memory candidate persist failed | error=%s", exc)

    if saved:
        logger.info(
            "memory candidates persisted | count=%d client_id=%s",
            len(saved),
            client_id,
        )
    return saved


def _coerce_memory_item(
    raw: Any,
    *,
    client_id: UUID | None,
    project_id: UUID | None,
    session_id: str | None,
) -> MemoryItem | None:
    if isinstance(raw, MemoryItem):
        item = raw
    elif isinstance(raw, dict):
        payload = dict(raw)
        if client_id is not None and not payload.get("client_id"):
            payload["client_id"] = client_id
        if project_id is not None and not payload.get("project_id"):
            payload["project_id"] = project_id
        if session_id and not payload.get("session_id"):
            payload["session_id"] = session_id
        try:
            item = MemoryItem.model_validate(payload)
        except Exception:
            content = str(payload.get("content") or "").strip()
            if not content:
                return None
            type_raw = str(payload.get("type") or MemoryType.FACT.value)
            try:
                mem_type = MemoryType(type_raw)
            except ValueError:
                mem_type = MemoryType.FACT
            item = MemoryItem(
                type=mem_type,
                content=content[:2000],
                metadata=dict(payload.get("metadata") or {}),
                importance=float(payload.get("importance") or 0.5),
                source=str(payload.get("source") or "system"),
                client_id=client_id,
                project_id=project_id,
                session_id=session_id,
            )
    else:
        return None

    if client_id is not None and item.client_id is None:
        item = item.model_copy(update={"client_id": client_id})
    if project_id is not None and item.project_id is None:
        item = item.model_copy(update={"project_id": project_id})
    if session_id and not item.session_id:
        item = item.model_copy(update={"session_id": session_id})
    return item
