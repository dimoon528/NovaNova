"""Ingest agency archive documents into Knowledge as exemplars + structure templates + brand.

Does not change Executive Decision / graph routing.
Watcher is opt-in and off by default (requires stable LLM budget).
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from app.agency_archive.brand import persist_brand_profile
from app.agency_archive.models import ArchiveIngestResult, StructureTemplate
from app.agency_archive.structure import (
    extract_structure_template,
    infer_document_type,
    infer_niche,
)
from app.brand_style.models import BrandProfile
from app.brand_style.profile_manager import BrandProfileManager
from app.knowledge.manager import KnowledgeManager
from app.knowledge.models import KnowledgeItem

logger = logging.getLogger(__name__)


class AgencyArchiveIngestor:
    """Seed Stage-5-compatible knowledge from past agency documents (offline-friendly)."""

    def __init__(
        self,
        knowledge_manager: KnowledgeManager,
        *,
        brand_manager: BrandProfileManager | None = None,
    ) -> None:
        self._knowledge = knowledge_manager
        self._brands = brand_manager

    async def ingest_document(
        self,
        *,
        client_id: UUID,
        title: str,
        document_ast: dict[str, Any] | None = None,
        text: str | None = None,
        document_type: str | None = None,
        niche: str | None = None,
        brand_profile: BrandProfile | dict[str, Any] | None = None,
        source_artifact_id: UUID | None = None,
        agency_wide: bool = True,
    ) -> ArchiveIngestResult:
        """Persist one archive document as exemplar + structure template (+ brand)."""
        result = ArchiveIngestResult()
        doc_type = document_type or infer_document_type(title, text)
        niche_value = niche or infer_niche(f"{title} {text or ''}")
        excerpt = (text or "").strip() or _excerpt_from_ast(document_ast)
        template = extract_structure_template(
            document_ast,
            document_type=doc_type,
            niche=niche_value,
            source_title=title,
        )

        if excerpt or template:
            exemplar = KnowledgeItem(
                client_id=client_id,
                title=f"Архив: {title[:80]}",
                category="exemplar_candidate",
                content=excerpt or _template_as_text(template),
                confidence=0.8,
                source_artifact_id=source_artifact_id,
                metadata={
                    "kind": "exemplar_candidate",
                    "source": "agency_archive",
                    "agency_wide": agency_wide,
                    "document_type": doc_type,
                    "niche": niche_value,
                    "structure_hint": template.sections if template else [],
                },
            )
            saved = await self._knowledge.add(exemplar)
            result.exemplars = 1
            result.knowledge_ids.append(str(saved.id))

        if template is not None:
            expertise = KnowledgeItem(
                client_id=client_id,
                title=f"Шаблон структуры: {doc_type}"
                + (f" / {niche_value}" if niche_value else ""),
                category="structure_template",
                content=_template_as_text(template),
                confidence=template.confidence,
                source_artifact_id=source_artifact_id,
                metadata={
                    "kind": "structure_template",
                    "source": "agency_archive",
                    "agency_wide": agency_wide,
                    "document_type": doc_type,
                    "niche": niche_value,
                    "structure_hint": template.sections,
                },
            )
            saved_t = await self._knowledge.add(expertise)
            # Also mirror as agency_expertise for Stage 5 Writer path
            mirror = KnowledgeItem(
                client_id=client_id,
                title=expertise.title,
                category="agency_expertise",
                content=expertise.content,
                confidence=expertise.confidence,
                source_artifact_id=source_artifact_id,
                metadata={
                    **expertise.metadata,
                    "kind": "agency_expertise",
                },
            )
            saved_m = await self._knowledge.add(mirror)
            result.templates = 1
            result.knowledge_ids.extend([str(saved_t.id), str(saved_m.id)])

        if brand_profile is not None:
            brand_item = await persist_brand_profile(
                knowledge_manager=self._knowledge,
                profile=brand_profile,
                client_id=client_id,
                brand_manager=self._brands,
            )
            if brand_item is not None:
                result.brands = 1
                result.knowledge_ids.append(str(brand_item.id))

        result.processed = 1
        logger.info(
            "agency archive ingested | client_id=%s title=%s exemplars=%d templates=%d brands=%d",
            client_id,
            title,
            result.exemplars,
            result.templates,
            result.brands,
        )
        return result

    async def ingest_many(
        self,
        *,
        client_id: UUID,
        documents: list[dict[str, Any]],
        agency_wide: bool = True,
    ) -> ArchiveIngestResult:
        aggregate = ArchiveIngestResult()
        for doc in documents:
            try:
                one = await self.ingest_document(
                    client_id=client_id,
                    title=str(doc.get("title") or "Archive document"),
                    document_ast=doc.get("document_ast"),
                    text=doc.get("text"),
                    document_type=doc.get("document_type"),
                    niche=doc.get("niche"),
                    brand_profile=doc.get("brand_profile"),
                    source_artifact_id=_as_uuid(doc.get("source_artifact_id")),
                    agency_wide=agency_wide,
                )
                aggregate.processed += one.processed
                aggregate.exemplars += one.exemplars
                aggregate.templates += one.templates
                aggregate.brands += one.brands
                aggregate.knowledge_ids.extend(one.knowledge_ids)
                aggregate.warnings.extend(one.warnings)
            except Exception as exc:
                aggregate.warnings.append(str(exc))
        return aggregate


def _template_as_text(template: StructureTemplate | None) -> str:
    if template is None:
        return ""
    niche = f" (ниша: {template.niche})" if template.niche else ""
    sections = ", ".join(template.sections)
    return (
        f"Типовая структура {template.document_type}{niche}: {sections}."
    )


def _excerpt_from_ast(document_ast: dict[str, Any] | None) -> str:
    if not isinstance(document_ast, dict):
        return ""
    parts: list[str] = []
    root = document_ast.get("root") or document_ast

    def walk(node: dict[str, Any]) -> None:
        if len(parts) >= 30:
            return
        content = str(node.get("content") or "").strip()
        node_type = str(node.get("node_type") or "")
        if content and node_type in {"heading", "paragraph", "section", "document"}:
            if not (content.startswith("[") and content.endswith("]")):
                parts.append(content)
        for child in node.get("children") or []:
            if isinstance(child, dict):
                walk(child)

    walk(root)
    return "\n".join(parts)[:8000]


def _as_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None
