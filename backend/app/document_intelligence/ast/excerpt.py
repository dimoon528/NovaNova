"""Plain-text excerpt from document AST for prompts and knowledge."""

from __future__ import annotations

from typing import Any


def document_excerpt(document_ast: dict[str, Any] | None, *, max_chars: int = 8000, line_limit: int = 40) -> str:
    if not isinstance(document_ast, dict):
        return ""
    parts: list[str] = []
    _walk_ast(document_ast.get("root") or document_ast, parts, limit=line_limit)
    return "\n".join(parts)[:max_chars]


def _walk_ast(node: dict[str, Any], parts: list[str], *, limit: int) -> None:
    if len(parts) >= limit:
        return
    content = node.get("content")
    node_type = str(node.get("node_type") or "")
    if content and node_type in {"heading", "paragraph", "section", "document", "bullet", "list_item"}:
        text = str(content).strip()
        if text and not (text.startswith("[") and text.endswith("]")):
            parts.append(text)
    for child in node.get("children") or []:
        if isinstance(child, dict):
            _walk_ast(child, parts, limit=limit)
