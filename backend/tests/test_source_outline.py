from pathlib import Path

from app.document_intelligence.source_outline import (
    build_seed_ast_from_sections,
    extract_source_sections,
    normalize_extracted_text,
)
from app.skills.builtin.document_creation_skill import _try_seed_attachment_rewrite


def test_extract_sections_from_leonis_report() -> None:
    text = Path("cmp_source.txt").read_text(encoding="utf-8")
    title, sections = extract_source_sections(text)
    assert title is not None
    assert "диагностике" in title.lower() or "Леонис" in title
    assert len(sections) >= 8
    titles = " | ".join(s["title"] for s in sections)
    assert "Общий вывод" in titles
    assert "Битрикс" in titles or "битрикс" in titles.lower()
    # Must not collapse into a KP outline
    assert "Предлагаемые услуги" not in titles


def test_seed_ast_mirrors_section_count() -> None:
    title, sections = extract_source_sections(
        "Отчёт по диагностике компании «Альфа»\n\n"
        "Общий вывод\n\n"
        "Компания сильна в продукте, но слаба в продажах.\n\n"
        "Проблема первичной обработки\n\n"
        "Менеджеры отвечают без квалификации лида.\n\n"
        "Итоговый вывод\n\n"
        "Нужен регламент и CRM-воронка.\n"
    )
    assert title
    assert len(sections) >= 3
    ast = build_seed_ast_from_sections(
        document_title=title,
        sections=sections,
        client_name="Яндекс",
    )
    assert ast.root.node_type.value == "document"
    assert len(ast.root.children) == len(sections)


def test_try_seed_rewrite_builds_report_not_kp() -> None:
    text = Path("cmp_source.txt").read_text(encoding="utf-8")
    context = {
        "attachment_rewrite": True,
        "deliverable_kind": "report",
        "client_name": "Яндекс",
        "attached_documents": [{"title": "report.pdf", "text": text}],
    }
    result = _try_seed_attachment_rewrite(context, "переделай под яндекс")
    assert result is not None
    assert result.document_ast is not None
    headings = [
        child.content
        for child in result.document_ast.root.children
        if child.content
    ]
    assert len(headings) >= 5
    joined = " ".join(headings)
    assert "Предлагаемые услуги" not in joined
    assert "Общий вывод" in joined or "диагностик" in joined.lower()


def test_try_seed_skips_explicit_kp() -> None:
    context = {
        "attachment_rewrite": True,
        "deliverable_kind": "commercial_proposal",
        "attached_documents": [{"title": "x.pdf", "text": "A" * 500}],
    }
    assert _try_seed_attachment_rewrite(context, "сделай КП") is None
