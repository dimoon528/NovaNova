"""Extract a reusable section outline from attached source document text."""

from __future__ import annotations

from typing import Any

from app.document_intelligence.ast.models import ASTNode, ASTNodeType, DocumentAST


def extract_source_sections(
    text: str,
    *,
    max_sections: int = 24,
    max_excerpt_chars: int = 1800,
) -> tuple[str | None, list[dict[str, str]]]:
    """Return (document_title, [{title, excerpt}, ...]) from source text.

    PDF extracts often lack blank paragraphs, so we detect headings line-by-line
    and join the following lines into each section body.
    """
    raw_lines = [ln.strip() for ln in (text or "").splitlines()]
    nonempty = [ln for ln in raw_lines if ln]
    if not nonempty:
        return None, []

    doc_title = nonempty[0] if _looks_like_document_title(nonempty[0]) else None

    heading_idxs: list[int] = []
    for i, line in enumerate(nonempty):
        if doc_title and i == 0:
            continue
        prev = nonempty[i - 1] if i > 0 else None
        if _looks_like_heading_line(line, previous=prev, is_first=(i == 0)):
            heading_idxs.append(i)

    if not heading_idxs:
        blob = " ".join(nonempty[1:] if doc_title else nonempty)
        return doc_title or nonempty[0][:160], [
            {"title": "Содержание", "excerpt": blob[:max_excerpt_chars]}
        ]

    section_idxs = heading_idxs
    sections: list[dict[str, str]] = []
    for i, start in enumerate(section_idxs):
        title = nonempty[start]
        end = section_idxs[i + 1] if i + 1 < len(section_idxs) else len(nonempty)
        body = nonempty[start + 1 : end]
        excerpt = " ".join(body).strip()
        if not excerpt:
            continue
        sections.append({"title": title[:160], "excerpt": excerpt[:max_excerpt_chars]})

    if not sections:
        blob = " ".join(nonempty)
        return doc_title or nonempty[0][:160], [
            {"title": "Содержание", "excerpt": blob[:max_excerpt_chars]}
        ]

    return doc_title, sections[:max_sections]


def _looks_like_document_title(line: str) -> bool:
    lowered = line.casefold()
    return any(
        marker in lowered
        for marker in ("отчёт", "отчет", "report", "диагностик", "анализ", "бриф", "стратег")
    ) or len(line) > 40


def _looks_like_heading_line(
    line: str,
    *,
    previous: str | None,
    is_first: bool,
) -> bool:
    text = line.strip()
    if len(text) < 8 or len(text) > 62:
        return False
    if text[-1] in ".!?;,":
        return False
    if not (text[0].isupper() or text[0].isdigit()):
        return False
    # Body wraps / sentence fragments
    if previous is not None and previous[-1] not in ".!?;:" and not is_first:
        # Allow heading after title line (no trailing punct on title)
        if not _looks_like_document_title(previous) and len(previous) > 62:
            return False
        if previous[-1] not in ".!?;:" and not _looks_like_document_title(previous):
            # previous looks like mid-paragraph wrap
            if len(previous) > 50 and previous[-1].islower():
                return False
    words = text.split()
    if len(words) > 12:
        return False
    return True


def build_seed_ast_from_sections(
    *,
    document_title: str,
    sections: list[dict[str, str]],
    client_name: str | None = None,
) -> DocumentAST:
    """Deterministic AST skeleton mirroring source sections (no LLM)."""
    root = ASTNode(node_type=ASTNodeType.DOCUMENT, content=document_title, children=[])
    for section in sections:
        title = section.get("title") or "Раздел"
        excerpt = (section.get("excerpt") or "").strip()
        placeholder = (
            f"[Адаптировать под {client_name}: {excerpt[:400]}]"
            if client_name
            else f"[Адаптировать: {excerpt[:400]}]"
        )
        section_node = ASTNode(
            node_type=ASTNodeType.SECTION,
            content=title,
            children=[
                ASTNode(node_type=ASTNodeType.HEADING, content=title, children=[]),
                ASTNode(
                    node_type=ASTNodeType.PARAGRAPH,
                    content=placeholder if excerpt else f"[Раздел: {title}]",
                    children=[],
                    attributes={"source_excerpt": excerpt} if excerpt else {},
                ),
            ],
        )
        root.children.append(section_node)

    return DocumentAST(root=root, node_count=_count_nodes(root))


def _count_nodes(node: ASTNode) -> int:
    total = 1
    for child in node.children:
        total += _count_nodes(child)
    return total


def attachment_source_text(context: dict[str, Any]) -> str:
    docs = list(context.get("attached_documents") or [])
    extensions = context.get("extensions") if isinstance(context.get("extensions"), dict) else {}
    if not docs:
        docs = list(extensions.get("attached_documents") or [])
    parts: list[str] = []
    for doc in docs:
        if isinstance(doc, dict) and (doc.get("text") or "").strip():
            parts.append(str(doc["text"]).strip())
    if not parts:
        images = list(context.get("attached_images") or [])
        if not images:
            images = list(extensions.get("attached_images") or [])
        for image in images:
            if isinstance(image, dict) and (image.get("description") or "").strip():
                parts.append(str(image["description"]).strip())
    extracted = context.get("extracted_content")
    if isinstance(extracted, dict) and extracted.get("text") and not parts:
        parts.append(str(extracted["text"]))
    return "\n\n".join(parts)


def normalize_extracted_text(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return " ".join(lines)
