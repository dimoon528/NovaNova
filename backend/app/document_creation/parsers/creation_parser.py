import json
from typing import Any

from app.agents.parsers.response_parser import ResponseParseError, extract_json_content
from app.document_intelligence.ast.builder import build_document_ast
from app.document_intelligence.ast.models import ASTNode, ASTNodeType, DocumentAST

# Soft gaps must not block AST / document path (agency KP often lacks these details).
_SOFT_MARKERS = (
    "аудитор",
    "конкурент",
    "audience",
    "competitor",
    "instagram",
    "рынк",
    "market",
    "оценк",
    "типичн",
    "предполож",
    "benchmark",
    "сегмент",
)


def is_soft_missing_item(item: str) -> bool:
    lowered = item.casefold()
    return any(marker in lowered for marker in _SOFT_MARKERS)


def partition_missing_information(items: list[str]) -> tuple[list[str], list[str]]:
    soft: list[str] = []
    hard: list[str] = []
    for raw in items:
        text = str(raw).strip()
        if not text:
            continue
        if is_soft_missing_item(text):
            soft.append(text)
        else:
            hard.append(text)
    return soft, hard


def parse_creation_response(raw: str) -> tuple[DocumentAST | None, list[str], dict[str, Any], str | None]:
    content = extract_json_content(raw)
    try:
        data = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ResponseParseError(f"Invalid JSON: {exc}") from exc

    missing_information = [str(x).strip() for x in (data.get("missing_information") or []) if str(x).strip()]
    soft_missing, hard_missing = partition_missing_information(missing_information)
    metadata = dict(data.get("metadata") or {})
    document_type = data.get("document_type")
    status = str(data.get("status") or "ready").lower()
    ast_data = data.get("ast")

    # Prefer a usable AST whenever the model provided one — soft gaps are assumptions.
    if isinstance(ast_data, dict):
        root = _parse_ast_node(ast_data)
        document_ast = build_document_ast(root)
        if soft_missing:
            assumptions = list(metadata.get("assumptions") or [])
            assumptions.extend(soft_missing)
            metadata["assumptions"] = assumptions
        if document_type:
            metadata["document_type"] = document_type
        # Keep only hard blockers in missing_information for observability; AST is usable.
        return document_ast, hard_missing, metadata, document_type

    if status == "incomplete" or hard_missing or soft_missing:
        if document_type:
            metadata["document_type"] = document_type
        return None, missing_information, metadata, document_type

    raise ResponseParseError("Missing ast object in creation response")


def _parse_ast_node(data: dict[str, Any]) -> ASTNode:
    node_type_raw = data.get("node_type")
    try:
        node_type = ASTNodeType(str(node_type_raw))
    except ValueError:
        node_type = ASTNodeType.PARAGRAPH

    children = [_parse_ast_node(child) for child in data.get("children") or [] if isinstance(child, dict)]
    return ASTNode(
        node_type=node_type,
        content=data.get("content"),
        attributes=dict(data.get("attributes") or {}),
        children=children,
    )
