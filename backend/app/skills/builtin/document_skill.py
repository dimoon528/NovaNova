from typing import Any

from app.skills.base.skill import BaseSkill
from app.skills.builtin.content_writer_skill import ContentWriterSkill
from app.skills.builtin.document_creation_skill import DocumentCreationSkill
from app.skills.builtin.document_render_skill import DocumentRenderSkill
from app.skills.models import Capability, SkillMetadata


class DocumentSkill(BaseSkill):
    """Alias for the full document path: structure → write → render.

    Capability `document_generation` must not be a stub: Executive/Planner may
    still request it as a single step; this skill runs the real pipeline.
    """

    def __init__(
        self,
        *,
        creation_skill: DocumentCreationSkill | None = None,
        writer_skill: ContentWriterSkill | None = None,
        render_skill: DocumentRenderSkill | None = None,
        llm_gateway: Any | None = None,
    ) -> None:
        self._creation = creation_skill or DocumentCreationSkill(llm_gateway=llm_gateway)
        self._writer = writer_skill or ContentWriterSkill(llm_gateway=llm_gateway)
        self._render = render_skill or DocumentRenderSkill()
        super().__init__(
            metadata=SkillMetadata(
                id="document_skill",
                name="document_skill",
                description="Полный цикл создания документа: структура → текст → файл",
                capabilities=[
                    "document_generation",
                    "document_modification",
                ],
                input_schema={
                    "type": "object",
                    "properties": {
                        "goal": {"type": "string"},
                        "context": {"type": "object"},
                        "brand_profile": {"type": "object"},
                        "document_ast": {"type": "object"},
                        "output_format": {"type": "string"},
                    },
                },
                output_schema={
                    "type": "object",
                    "properties": {
                        "status": {"type": "string"},
                        "document_ast": {"type": "object"},
                        "render_result": {"type": "object"},
                    },
                },
            ),
            capabilities=[
                Capability(
                    name="document_generation",
                    description=(
                        "Создание готового документа (структура + текст консультанта + файл). "
                        "Предпочтительнее явная цепочка document_creation → document_writing → document_rendering."
                    ),
                    category="document",
                ),
                Capability(
                    name="document_modification",
                    description="Изменение существующего документа по правкам (через revision path)",
                    category="document",
                ),
            ],
        )

    async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        capability = str(payload.get("capability") or "document_generation")
        if capability == "document_modification":
            # Revision loop (stage 2) owns true modification; here re-run write+render if AST given.
            if payload.get("document_ast") is None:
                return {
                    "status": "failed",
                    "skill": self.name(),
                    "message": "document_modification requires document_ast; use revision flow for free-text edits",
                }
            return await self._write_and_render(payload)

        return await self._full_pipeline(payload)

    async def _full_pipeline(self, payload: dict[str, Any]) -> dict[str, Any]:
        working = dict(payload)
        if working.get("document_ast") is None:
            created = await self._creation.execute(working)
            if created.get("status") not in {"completed", "incomplete"}:
                return {**created, "skill": self.name(), "pipeline_step": "document_creation"}
            if created.get("document_ast") is None:
                return {
                    "status": "incomplete",
                    "skill": self.name(),
                    "pipeline_step": "document_creation",
                    "message": "document structure incomplete",
                    "missing_information": created.get("missing_information") or [],
                    "document_creation_result": created.get("document_creation_result"),
                }
            working.update({k: v for k, v in created.items() if k != "skill" and v is not None})
            # Keep rewrite context (source sections) for the writer
            if created.get("context"):
                merged_ctx = dict(working.get("context") or {})
                merged_ctx.update(
                    {
                        k: v
                        for k, v in created["context"].items()
                        if k
                        in {
                            "source_sections",
                            "source_document_title",
                            "attachment_rewrite",
                            "attached_documents",
                            "deliverable_kind",
                            "client_name",
                        }
                        and v is not None
                    }
                )
                working["context"] = merged_ctx
            elif created.get("source_sections"):
                merged_ctx = dict(working.get("context") or {})
                merged_ctx["source_sections"] = created["source_sections"]
                merged_ctx["attachment_rewrite"] = True
                working["context"] = merged_ctx

        return await self._write_and_render(working)

    async def _write_and_render(self, payload: dict[str, Any]) -> dict[str, Any]:
        written = await self._writer.execute(payload)
        if written.get("status") != "completed" or written.get("document_ast") is None:
            return {**written, "skill": self.name(), "pipeline_step": "document_writing"}

        render_payload = {
            **payload,
            "document_ast": written["document_ast"],
            "brand_profile": written.get("brand_profile") or payload.get("brand_profile"),
        }
        rendered = await self._render.execute(render_payload)
        if rendered.get("status") != "completed":
            return {
                **rendered,
                "skill": self.name(),
                "pipeline_step": "document_rendering",
                "document_ast": written["document_ast"],
                "content_write_result": written.get("content_write_result"),
            }

        return {
            "status": "completed",
            "skill": self.name(),
            "pipeline_step": "document_generation",
            "document_ast": written["document_ast"],
            "content_write_result": written.get("content_write_result"),
            "render_result": rendered.get("render_result"),
            "document_creation_result": payload.get("document_creation_result"),
            "brand_profile": render_payload.get("brand_profile"),
        }
