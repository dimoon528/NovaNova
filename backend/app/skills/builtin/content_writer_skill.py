from typing import Any

from app.brand_style.models import BrandProfile
from app.document_intelligence.ast.models import DocumentAST
from app.document_writing.models import ContentWriteRequest
from app.document_writing.placeholders import count_placeholders
from app.document_writing.writer import ContentWriter
from app.skills.base.skill import BaseSkill
from app.skills.models import Capability, SkillMetadata


class ContentWriterSkill(BaseSkill):
    """Fills document AST with consultant-grade text (no placeholders)."""

    def __init__(
        self,
        writer: ContentWriter | None = None,
        llm_gateway: Any | None = None,
    ) -> None:
        if writer is None:
            from app.llm.gateway import LLMGateway, create_llm_gateway

            gateway = llm_gateway or create_llm_gateway()
            if not isinstance(gateway, LLMGateway):
                raise TypeError("llm_gateway must be an LLMGateway instance")
            writer = ContentWriter(gateway)
        self._writer = writer
        super().__init__(
            metadata=SkillMetadata(
                id="content_writer_skill",
                name="content_writer_skill",
                description="Написание финального текста документа по структуре AST",
                capabilities=["document_writing"],
                input_schema={
                    "type": "object",
                    "properties": {
                        "goal": {"type": "string"},
                        "document_ast": {"type": "object"},
                        "context": {"type": "object"},
                        "brand_profile": {"type": "object"},
                    },
                },
                output_schema={
                    "type": "object",
                    "properties": {
                        "status": {"type": "string"},
                        "document_ast": {"type": "object"},
                        "content_write_result": {"type": "object"},
                    },
                },
            ),
            capabilities=[
                Capability(
                    name="document_writing",
                    description="Заполнение структуры документа текстом уровня Senior Consultant",
                    category="document",
                ),
            ],
        )

    async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        goal = payload.get("goal") or payload.get("user_goal") or payload.get("description")
        ast_raw = payload.get("document_ast") or payload.get("document_structure")
        if not goal:
            return {
                "status": "failed",
                "skill": self.name(),
                "message": "goal is required for document writing",
                "payload_keys": list(payload.keys()),
            }
        if ast_raw is None:
            return {
                "status": "failed",
                "skill": self.name(),
                "message": "document_ast is required for document writing",
                "payload_keys": list(payload.keys()),
            }

        document_ast = ast_raw if isinstance(ast_raw, DocumentAST) else DocumentAST.model_validate(ast_raw)

        brand_profile = None
        brand_raw = payload.get("brand_profile")
        if brand_raw is not None:
            brand_profile = (
                brand_raw if isinstance(brand_raw, BrandProfile) else BrandProfile.model_validate(brand_raw)
            )

        context = dict(payload.get("context") or {})
        for key in (
            "attached_documents",
            "attachment_rewrite",
            "source_sections",
            "deliverable_kind",
            "client_name",
            "source_brand_profile",
            "brand_profile",
        ):
            if payload.get(key) is not None and key not in context:
                context[key] = payload[key]

        rewrite = bool(context.get("attachment_rewrite") or context.get("source_sections") or context.get("attached_documents"))
        exemplars = [] if rewrite else list(
            payload.get("exemplars")
            or context.get("exemplar_context")
            or []
        )
        learning_rules = list(
            payload.get("learning_rules")
            or context.get("learning_rules")
            or context.get("learning_context")
            or []
        )

        if brand_profile is None:
            from app.brand_style.resolve import resolve_brand_profile

            brand_profile = resolve_brand_profile(payload=payload, context=context)

        request = ContentWriteRequest(
            user_goal=str(goal),
            document_ast=document_ast,
            context=context,
            brand_profile=brand_profile,
            exemplars=exemplars,
            learning_rules=learning_rules,
            document_type=payload.get("document_type")
            or (document_ast.root.attributes or {}).get("document_type"),
            deliverable_kind=payload.get("deliverable_kind") or context.get("deliverable_kind"),
            requirements=list(payload.get("requirements") or []),
        )

        result = await self._writer.write(request, trace_id=str(payload.get("trace_id") or "-"))
        filled = result.document_ast
        return {
            "status": "completed" if filled is not None else "failed",
            "skill": self.name(),
            "document_ast": filled.model_dump(mode="json") if filled else None,
            "content_write_result": result.model_dump(mode="json"),
            "placeholder_count_before": result.placeholder_count_before,
            "placeholder_count_after": count_placeholders(filled),
            "brand_profile": brand_profile.model_dump(mode="json") if brand_profile else payload.get("brand_profile"),
        }
