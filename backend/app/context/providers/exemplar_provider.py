"""Select 1–3 best past documents of a similar type for the Content Writer."""

from __future__ import annotations

import logging
from typing import Any

from app.context.models import ContextRequest
from app.context.providers.base import ContextProvider
from app.file_processing.processor import FileProcessor
from app.knowledge.manager import KnowledgeManager
from app.repositories.artifact_repository import ArtifactRepository
from app.storage.storage_interface import StorageInterface

logger = logging.getLogger(__name__)

_DOC_TYPE_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("commercial_proposal", ("кп", "коммерческ", "proposal", "offer")),
    ("presentation", ("презентац", "pptx", "slides", "deck")),
    ("report", ("отчет", "отчёт", "report", "аналитик")),
    ("strategy", ("стратег", "strategy", "позиционир")),
    ("brief", ("бриф", "brief")),
)


class ExemplarContextProvider(ContextProvider):
    """Builds exemplar_context from client knowledge + project artifacts."""

    name = "exemplar"

    def __init__(
        self,
        *,
        knowledge_manager: KnowledgeManager | None = None,
        artifact_repository: ArtifactRepository | None = None,
        storage: StorageInterface | None = None,
        file_processor: FileProcessor | None = None,
        limit: int = 3,
    ) -> None:
        self._knowledge = knowledge_manager
        self._artifacts = artifact_repository
        self._storage = storage
        self._file_processor = file_processor or FileProcessor()
        self._limit = limit

    async def fetch(self, request: ContextRequest) -> dict[str, Any]:
        doc_type = _infer_document_type(request.user_input)
        niche = _infer_niche(request.user_input)
        candidates: list[dict[str, Any]] = []

        if self._knowledge is not None:
            if request.client_id is not None:
                items = await self._knowledge.get_context_for_client(
                    request.client_id,
                    query=request.user_input,
                    limit=15,
                )
                for item in items:
                    candidates.append(_normalize_knowledge_item(item, doc_type))
                for category in ("exemplar_candidate", "agency_expertise", "structure_template"):
                    extras = await self._knowledge.search(
                        client_id=request.client_id,
                        category=category,
                        limit=5,
                    )
                    for item in extras:
                        candidates.append(
                            _normalize_knowledge_item(
                                {
                                    "title": item.title,
                                    "content": item.content,
                                    "category": item.category,
                                    "confidence": item.confidence,
                                    "metadata": item.metadata,
                                    "kind": item.category,
                                },
                                doc_type,
                            )
                        )

            # Agency-wide archive exemplars (Stage 6): same type/niche, any client
            for category in ("exemplar_candidate", "structure_template", "agency_expertise"):
                agency_items = await self._knowledge.search(
                    client_id=None,
                    category=category,
                    query=None,
                    limit=12,
                )
                for item in agency_items:
                    meta = item.metadata or {}
                    item_type = str(meta.get("document_type") or "")
                    is_archive = bool(meta.get("agency_wide") or meta.get("source") == "agency_archive")
                    if not is_archive and item_type and item_type != doc_type:
                        continue
                    if item_type and item_type != doc_type and doc_type != "document":
                        # Soft keep archive items of other types only if niche matches
                        if not (niche and str(meta.get("niche") or "").lower() == niche.lower()):
                            continue
                    candidates.append(
                        _normalize_knowledge_item(
                            {
                                "title": item.title,
                                "content": item.content,
                                "category": item.category,
                                "confidence": item.confidence,
                                "metadata": meta,
                                "kind": item.category,
                                "niche": meta.get("niche"),
                                "document_type": meta.get("document_type"),
                            },
                            doc_type,
                        )
                    )

        if self._artifacts is not None and request.project_id is not None:
            artifacts = await self._artifacts.list_by_project(request.project_id, limit=20)
            for artifact in artifacts:
                candidates.append(await _normalize_artifact(artifact, doc_type, self))

        ranked = _rank_exemplars(candidates, doc_type, niche=niche)[: self._limit]
        if not ranked:
            return {}
        return {"exemplar_context": ranked}


def _infer_document_type(user_input: str) -> str:
    lowered = (user_input or "").lower()
    for doc_type, hints in _DOC_TYPE_HINTS:
        if any(hint in lowered for hint in hints):
            return doc_type
    return "document"


def _normalize_knowledge_item(item: dict[str, Any] | Any, doc_type: str) -> dict[str, Any]:
    if isinstance(item, dict):
        meta = item.get("metadata") or {}
        title = item.get("title") or item.get("name") or item.get("key") or "knowledge"
        text = item.get("content") or item.get("text") or item.get("value") or ""
        score = float(item.get("score") or item.get("confidence") or 0.5)
        category = str(item.get("category") or "")
        item_type = str(
            item.get("document_type")
            or meta.get("document_type")
            or item.get("kind")
            or item.get("type")
            or doc_type
        )
        if category == "exemplar_candidate":
            score += 0.25
        if category == "agency_expertise":
            score += 0.2
        if category == "structure_template":
            score += 0.22
        if meta.get("source") == "agency_archive" or meta.get("agency_wide"):
            score += 0.1
        return {
            "source": "knowledge",
            "title": str(title),
            "document_type": item_type,
            "niche": item.get("niche") or meta.get("niche"),
            "text": str(text)[:8000],
            "structure_hint": item.get("structure")
            or item.get("outline")
            or item.get("structure_hint")
            or meta.get("structure_hint"),
            "score": score,
            "category": category,
        }
    return {
        "source": "knowledge",
        "title": "knowledge",
        "document_type": doc_type,
        "text": str(item)[:8000],
        "structure_hint": None,
        "score": 0.4,
    }


async def _normalize_artifact(artifact: Any, doc_type: str, provider: ExemplarContextProvider) -> dict[str, Any]:
    name = getattr(artifact, "name", None) or "artifact"
    artifact_type = getattr(artifact, "artifact_type", None) or doc_type
    mime = getattr(artifact, "mime_type", None) or ""
    score = 0.55
    name_l = str(name).lower()
    if any(hint in name_l for hint in next((h for t, h in _DOC_TYPE_HINTS if t == doc_type), ())):
        score += 0.25
    if "docx" in mime or "presentation" in mime:
        score += 0.1
    text = await _artifact_text(provider, artifact)
    return {
        "source": "artifact",
        "title": str(name),
        "document_type": str(artifact_type),
        "text": text[:8000],
        "structure_hint": None,
        "score": score,
        "artifact_id": str(getattr(artifact, "id", "")),
        "mime_type": mime,
    }


async def _artifact_text(provider: ExemplarContextProvider, artifact: Any) -> str:
    metadata = getattr(artifact, "metadata_", None) or getattr(artifact, "metadata", None) or {}
    if isinstance(metadata, dict):
        for key in ("extracted_text", "text", "content", "plain_text"):
            value = metadata.get(key)
            if value and str(value).strip():
                return str(value).strip()

    description = getattr(artifact, "description", None) or ""
    if description and len(str(description).strip()) > 80:
        return str(description).strip()

    storage_path = getattr(artifact, "storage_path", None)
    if not storage_path or provider._storage is None:
        return str(description).strip()

    try:
        data = await provider._storage.download(storage_path)
        filename = storage_path.rsplit("/", 1)[-1]
        mime = getattr(artifact, "mime_type", None)
        extracted = provider._file_processor.process_bytes(data, filename, mime_type=mime)
        text = (extracted.text or "").strip()
        if text:
            return text
    except Exception as exc:
        logger.debug(
            "exemplar artifact text load failed | artifact_id=%s error=%s",
            getattr(artifact, "id", ""),
            exc,
        )
    return str(description).strip()


def _infer_niche(user_input: str) -> str | None:
    lowered = (user_input or "").lower()
    niches = (
        ("строител", "строительство"),
        ("стоматолог", "стоматология"),
        ("медицин", "медицина"),
        ("недвижим", "недвижимость"),
        ("it", "IT"),
        ("айти", "IT"),
    )
    for needle, label in niches:
        if needle in lowered:
            return label
    return None


def _rank_exemplars(
    candidates: list[dict[str, Any]],
    doc_type: str,
    *,
    niche: str | None = None,
) -> list[dict[str, Any]]:
    def key(item: dict[str, Any]) -> float:
        score = float(item.get("score") or 0)
        item_type = str(item.get("document_type") or "").lower()
        if doc_type in item_type or item_type in doc_type:
            score += 0.3
        if niche and str(item.get("niche") or "").lower() == niche.lower():
            score += 0.35
        if item.get("text"):
            score += min(0.25, len(str(item["text"])) / 8000)
        if item.get("structure_hint"):
            score += 0.1
        return score

    # Dedupe by title+text prefix
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in sorted(candidates, key=key, reverse=True):
        fingerprint = f"{item.get('title')}|{str(item.get('text') or '')[:80]}"
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        unique.append(item)
    return unique
