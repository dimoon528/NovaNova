"""Stage 1: Content Writer, document_generation pipeline, placeholders fail Quality."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.adapters.telegram.presenter import format_approval_message, format_completion_message, format_delivery_summary
from app.document_intelligence.ast.models import ASTNode, ASTNodeType, DocumentAST
from app.document_writing.placeholders import count_placeholders, has_placeholders, is_placeholder_text
from app.document_writing.models import ContentWriteRequest, ContentWriteResult
from app.quality.checks.structure_check import StructureCheck
from app.quality.models import IssueSeverity
from app.skills.builtin.content_writer_skill import ContentWriterSkill
from app.skills.builtin.document_skill import DocumentSkill
from app.skills.registry import create_capability_registry


def _skeleton_ast() -> DocumentAST:
    root = ASTNode(
        node_type=ASTNodeType.DOCUMENT,
        content="КП",
        children=[
            ASTNode(
                node_type=ASTNodeType.SECTION,
                content="О клиенте",
                children=[
                    ASTNode(node_type=ASTNodeType.HEADING, content="О компании"),
                    ASTNode(node_type=ASTNodeType.PARAGRAPH, content="[Client overview section]"),
                ],
            )
        ],
    )
    return DocumentAST(root=root, node_count=4)


def test_placeholder_detection() -> None:
    assert is_placeholder_text("[Client overview section]")
    assert not is_placeholder_text("Мы предлагаем комплексный подход к digital-маркетингу.")
    ast = _skeleton_ast()
    assert has_placeholders(ast)
    assert count_placeholders(ast) >= 1


def test_structure_check_fails_on_placeholders() -> None:
    issues = StructureCheck().run(document_ast=_skeleton_ast())
    assert any(i.severity == IssueSeverity.CRITICAL for i in issues)
    assert any("placeholder" in i.description.lower() for i in issues)


def test_presenter_hides_quality_score_and_capabilities() -> None:
    text = format_completion_message({"quality_check": {"score": 0.95}})
    assert "Quality score" not in text
    delivery = format_delivery_summary(
        [{"name": "kp.docx", "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}],
        {"quality_check": {"score": 0.95}},
    )
    assert "Quality score" not in delivery
    plan = format_approval_message(
        {"steps": [{"description": "Пишу документ", "capability": "document_writing"}]}
    )
    assert "document_writing" not in plan
    assert "Пишу документ" in plan


@pytest.mark.asyncio
async def test_content_writer_skill_fills_ast() -> None:
    class FakeWriter:
        async def write(self, request: ContentWriteRequest, *, trace_id: str = "-") -> ContentWriteResult:
            filled = DocumentAST(
                root=ASTNode(
                    node_type=ASTNodeType.DOCUMENT,
                    content="КП",
                    children=[
                        ASTNode(
                            node_type=ASTNodeType.SECTION,
                            content="О клиенте",
                            children=[
                                ASTNode(node_type=ASTNodeType.HEADING, content="О компании"),
                                ASTNode(
                                    node_type=ASTNodeType.PARAGRAPH,
                                    content="Компания работает на рынке B2B и усиливает digital-канал.",
                                ),
                            ],
                        )
                    ],
                ),
                node_count=4,
            )
            return ContentWriteResult(document_ast=filled, placeholder_count_before=1, placeholder_count_after=0)

    skill = ContentWriterSkill(writer=FakeWriter())  # type: ignore[arg-type]
    result = await skill.execute(
        {
            "goal": "Сделай КП для клиента",
            "document_ast": _skeleton_ast().model_dump(mode="json"),
            "context": {"exemplar_context": [{"title": "past", "text": "пример"}]},
        }
    )
    assert result["status"] == "completed"
    assert result["placeholder_count_after"] == 0
    assert "[Client" not in str(result["document_ast"])


@pytest.mark.asyncio
async def test_document_generation_alias_runs_pipeline() -> None:
    class FakeCreation:
        async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
            return {
                "status": "completed",
                "document_ast": _skeleton_ast().model_dump(mode="json"),
                "document_creation_result": {"ok": True},
            }

    class FakeWriterSkill:
        async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
            assert payload.get("document_ast") is not None
            filled = {
                "root": {
                    "node_type": "document",
                    "content": "КП",
                    "attributes": {},
                    "children": [
                        {
                            "node_type": "paragraph",
                            "content": "Готовый текст консультанта без плейсхолдеров.",
                            "attributes": {},
                            "children": [],
                        }
                    ],
                },
                "node_count": 2,
            }
            return {"status": "completed", "document_ast": filled, "content_write_result": {}}

    class FakeRender:
        async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
            assert payload.get("document_ast") is not None
            return {
                "status": "completed",
                "render_result": {"artifact_id": str(uuid4()), "output_format": "docx"},
            }

    skill = DocumentSkill(
        creation_skill=FakeCreation(),  # type: ignore[arg-type]
        writer_skill=FakeWriterSkill(),  # type: ignore[arg-type]
        render_skill=FakeRender(),  # type: ignore[arg-type]
    )
    result = await skill.execute({"goal": "Сделай КП", "capability": "document_generation"})
    assert result["status"] == "completed"
    assert result["render_result"]["output_format"] == "docx"
    assert result["document_ast"] is not None


def test_registry_has_document_writing_and_generation() -> None:
    registry = create_capability_registry()
    names = {c.name for c in registry.list_available()}
    assert "document_writing" in names
    assert "document_creation" in names
    assert "document_rendering" in names
    assert "document_generation" in names
    skill = registry.get_skill_for_capability("document_generation")
    assert skill is not None
    assert skill.metadata().id == "document_skill"
