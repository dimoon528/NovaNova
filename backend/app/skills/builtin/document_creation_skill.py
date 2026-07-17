from typing import Any

from app.document_creation.creator import DocumentCreator
from app.document_creation.memory_preparer import prepare_document_creation_memory_items
from app.document_creation.models import DocumentCreationRequest, DocumentCreationResult
from app.skills.base.skill import BaseSkill
from app.skills.models import Capability, SkillMetadata


class DocumentCreationSkill(BaseSkill):
    """Creates document AST structure from user goal and context."""

    def __init__(
        self,
        creator: DocumentCreator | None = None,
        llm_gateway: Any | None = None,
    ) -> None:
        if creator is None:
            from app.document_creation.generators.ast_generator import DocumentASTGenerator
            from app.llm.gateway import LLMGateway, create_llm_gateway

            gateway = llm_gateway or create_llm_gateway()
            if not isinstance(gateway, LLMGateway):
                raise TypeError("llm_gateway must be an LLMGateway instance")
            creator = DocumentCreator(DocumentASTGenerator(gateway))
        self._creator = creator
        super().__init__(
            metadata=SkillMetadata(
                id="document_creation_skill",
                name="document_creation_skill",
                description="Создание структуры документа из пользовательской задачи",
                capabilities=["document_creation"],
                input_schema={
                    "type": "object",
                    "properties": {
                        "goal": {"type": "string"},
                        "context": {"type": "object"},
                        "brand_profile": {"type": "object"},
                        "document_type": {"type": "string"},
                    },
                },
                output_schema={
                    "type": "object",
                    "properties": {
                        "status": {"type": "string"},
                        "document_creation_result": {"type": "object"},
                    },
                },
            ),
            capabilities=[
                Capability(
                    name="document_creation",
                    description="Генерация структуры документа (AST) из задачи пользователя",
                    category="document",
                ),
            ],
        )

    async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        goal = payload.get("goal") or payload.get("user_goal") or payload.get("description")
        if not goal:
            return {
                "status": "failed",
                "skill": self.name(),
                "message": "goal is required for document creation",
                "payload_keys": list(payload.keys()),
            }

        brand_profile = None
        brand_raw = payload.get("brand_profile")
        if brand_raw is not None:
            from app.brand_style.models import BrandProfile

            brand_profile = (
                brand_raw if isinstance(brand_raw, BrandProfile) else BrandProfile.model_validate(brand_raw)
            )

        context = _merge_creation_context(payload)
        gateway = getattr(getattr(self._creator, "_ast_generator", None), "_gateway", None)
        await _enrich_short_image_source(context, gateway)

        seeded = _try_seed_attachment_rewrite(context, str(goal))
        if seeded is not None:
            memory_items = prepare_document_creation_memory_items(
                seeded,
                client_id=payload.get("client_id"),
                project_id=payload.get("project_id"),
                session_id=payload.get("session_id"),
            )
            return {
                "status": "completed",
                "skill": self.name(),
                "document_creation_result": seeded.model_dump(mode="json"),
                "document_ast": seeded.document_ast.model_dump(mode="json") if seeded.document_ast else None,
                "missing_information": [],
                "memory_candidates": [item.model_dump(mode="json") for item in memory_items],
                "structure_source": "attachment_outline",
                "source_sections": seeded.metadata.get("source_sections") or [],
                "context": context,
            }

        from app.document_intelligence.deliverable import _is_recreate_request
        from app.document_intelligence.source_outline import attachment_source_text

        source_text = attachment_source_text(context)
        rewrite = bool(context.get("attachment_rewrite")) or bool(
            context.get("attached_documents") or context.get("attached_images")
        )
        if rewrite and _is_recreate_request(str(goal)) and len(source_text.strip()) < 80:
            return {
                "status": "incomplete",
                "skill": self.name(),
                "message": (
                    "Не удалось достаточно прочитать текст со скрина, чтобы воссоздать документ. "
                    "Пришлите более чёткое фото или PDF/DOCX — сделаю один в один."
                ),
                "missing_information": ["readable_source_document"],
                "document_creation_result": {
                    "status": "incomplete",
                    "missing_information": ["readable_source_document"],
                    "metadata": {"title": "Документ со скрина"},
                },
                "context": context,
            }

        request = DocumentCreationRequest(
            user_goal=str(goal),
            context=context,
            brand_profile=brand_profile,
            document_type=payload.get("document_type"),
            requirements=list(payload.get("requirements") or []),
        )

        result = await self._creator.create(
            request,
            available_capabilities=list(payload.get("available_capabilities") or []),
            trace_id=str(payload.get("trace_id") or "-"),
        )
        memory_items = prepare_document_creation_memory_items(
            result,
            client_id=payload.get("client_id"),
            project_id=payload.get("project_id"),
            session_id=payload.get("session_id"),
        )

        return {
            "status": "completed" if result.document_ast else "incomplete",
            "skill": self.name(),
            "document_creation_result": result.model_dump(mode="json"),
            "document_ast": result.document_ast.model_dump(mode="json") if result.document_ast else None,
            "missing_information": result.missing_information,
            "memory_candidates": [item.model_dump(mode="json") for item in memory_items],
        }


def _try_seed_attachment_rewrite(
    context: dict[str, Any],
    goal: str,
) -> DocumentCreationResult | None:
    """When rewriting an attachment, mirror its outline instead of inventing a КП template."""
    rewrite = (
        bool(context.get("attachment_rewrite"))
        or bool(context.get("attached_documents"))
        or bool(context.get("attached_images"))
    )
    if not rewrite:
        return None

    from app.document_intelligence.deliverable import user_explicitly_wants_kp

    # Explicit КП request: keep free-form creation, source text still in context.
    if user_explicitly_wants_kp(goal):
        return None

    from app.document_intelligence.source_outline import (
        attachment_source_text,
        build_seed_ast_from_sections,
        extract_source_sections,
    )
    import logging

    logger = logging.getLogger(__name__)

    source_text = attachment_source_text(context)
    from_image = bool(context.get("attached_images")) or any(
        isinstance(doc, dict) and doc.get("from_image")
        for doc in (context.get("attached_documents") or [])
    )
    min_chars = 80 if from_image else 200
    min_sections = 1 if from_image else 2
    if len(source_text.strip()) < min_chars:
        logger.info("attachment rewrite seed skipped | reason=short_source chars=%d", len(source_text))
        return None

    doc_title, sections = extract_source_sections(source_text)
    if len(sections) < min_sections:
        logger.info("attachment rewrite seed skipped | reason=few_sections count=%d", len(sections))
        return None

    client_name = context.get("client_name")
    title = str(context.get("document_title") or doc_title or "Документ")[:200]
    if client_name and doc_title and str(client_name) not in title:
        title = f"{doc_title} — {client_name}"

    ast = build_seed_ast_from_sections(
        document_title=title,
        sections=sections,
        client_name=str(client_name) if client_name else None,
    )
    context["source_sections"] = sections
    context["source_document_title"] = doc_title
    context["attachment_rewrite"] = True
    logger.info(
        "attachment rewrite seeded from outline | sections=%d title=%s",
        len(sections),
        title[:80],
    )
    return DocumentCreationResult(
        document_ast=ast,
        metadata={
            "title": title,
            "summary": "Структура взята из приложенного документа",
            "structure_source": "attachment_outline",
            "section_count": len(sections),
            "source_sections": sections,
            "source_document_title": doc_title,
        },
        missing_information=[],
    )


async def _enrich_short_image_source(context: dict[str, Any], gateway: Any | None) -> None:
    """Second-pass vision when the first screenshot extract was too short."""
    if gateway is None:
        return
    from app.document_intelligence.source_outline import attachment_source_text
    import base64
    import logging

    logger = logging.getLogger(__name__)
    source = attachment_source_text(context)
    if len(source.strip()) >= 200:
        return

    images = list(context.get("attached_images") or [])
    for image in images:
        if not isinstance(image, dict):
            continue
        raw_b64 = image.get("image_b64")
        if not raw_b64:
            continue
        try:
            data = base64.b64decode(raw_b64)
        except Exception:
            continue
        mime = image.get("image_mime") or image.get("mime_type") or "image/jpeg"
        try:
            text = (
                await gateway.vision(
                    (
                        "Полная расшифровка текста и структуры документа на скрине для DOCX. "
                        "Заголовок, секции, абзацы дословно. Без выдуманного КП/отчёта агентства."
                    ),
                    [(data, mime)],
                    system=(
                        "Extract document text from the image faithfully. "
                        "Do not invent marketing sections."
                    ),
                    max_tokens=4096,
                )
            ).strip()
        except Exception as exc:  # noqa: BLE001
            logger.warning("creation-time vision enrich failed | error=%s", exc)
            continue
        if len(text) <= len((image.get("description") or "").strip()):
            continue
        image["description"] = text
        image["chars"] = len(text)
        logger.info("creation-time vision enrich ok | chars=%d", len(text))

        docs = list(context.get("attached_documents") or [])
        if not docs:
            context["attached_documents"] = [
                {
                    "title": image.get("filename") or "Скрин документа.jpg",
                    "text": text,
                    "mime_type": mime,
                    "from_image": True,
                }
            ]
        else:
            for doc in docs:
                if isinstance(doc, dict) and doc.get("from_image"):
                    doc["text"] = text


def _merge_creation_context(payload: dict[str, Any]) -> dict[str, Any]:
    """Flatten attached documents into the creation context for the AST prompt."""
    context = dict(payload.get("context") or {})
    for key in (
        "attached_documents",
        "attached_images",
        "attached_transcripts",
        "deliverable_kind",
        "attachment_rewrite",
        "extracted_content",
        "client_name",
        "document_title",
    ):
        if payload.get(key) is not None and key not in context:
            context[key] = payload[key]
    extensions = context.get("extensions") if isinstance(context.get("extensions"), dict) else {}
    for key in (
        "attached_documents",
        "attached_images",
        "attached_transcripts",
        "deliverable_kind",
        "attachment_rewrite",
        "client_name",
        "document_title",
    ):
        if key not in context and extensions.get(key) is not None:
            context[key] = extensions[key]
    return context
