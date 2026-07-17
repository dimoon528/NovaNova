"""Reverse-engineer document structure templates from AST (no LLM, no Decision)."""

from __future__ import annotations

from typing import Any

from app.agency_archive.models import StructureTemplate


def extract_structure_template(
    document_ast: dict[str, Any] | Any | None,
    *,
    document_type: str = "document",
    niche: str | None = None,
    source_title: str | None = None,
) -> StructureTemplate | None:
    """Build a reusable section outline from a document AST."""
    if document_ast is None:
        return None
    if hasattr(document_ast, "model_dump"):
        payload = document_ast.model_dump(mode="json")
    elif isinstance(document_ast, dict):
        payload = document_ast
    else:
        return None

    root = payload.get("root") or payload
    sections = _collect_section_titles(root)
    if len(sections) < 2:
        return None

    return StructureTemplate(
        document_type=document_type or "document",
        niche=niche,
        sections=sections[:16],
        source_title=source_title,
        confidence=0.75 if len(sections) >= 3 else 0.6,
        metadata={"source": "agency_archive", "kind": "structure_template"},
    )


def infer_document_type(title: str | None, text: str | None = None) -> str:
    blob = f"{title or ''} {text or ''}".lower()
    if any(x in blob for x in ("кп", "коммерческ", "proposal", "offer")):
        return "commercial_proposal"
    if any(x in blob for x in ("свот", "swot")):
        return "swot"
    if any(x in blob for x in ("презентац", "pptx", "slides")):
        return "presentation"
    if any(x in blob for x in ("стратег", "strategy")):
        return "strategy"
    if any(x in blob for x in ("отчет", "отчёт", "report")):
        return "report"
    if any(x in blob for x in ("бриф", "brief")):
        return "brief"
    return "document"


def infer_niche(text: str | None) -> str | None:
    lowered = (text or "").lower()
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
        ("логистик", "логистика"),
        ("финтех", "финтех"),
    )
    for needle, label in niches:
        if needle in lowered:
            return label
    return None


def _collect_section_titles(node: dict[str, Any]) -> list[str]:
    titles: list[str] = []
    node_type = str(node.get("node_type") or "")
    content = str(node.get("content") or "").strip()
    if content and node_type in {"heading", "section"} and not _is_placeholder(content):
        titles.append(content[:120])
    for child in node.get("children") or []:
        if isinstance(child, dict):
            for title in _collect_section_titles(child):
                if title not in titles:
                    titles.append(title)
    return titles


def _is_placeholder(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith("[") and stripped.endswith("]")
