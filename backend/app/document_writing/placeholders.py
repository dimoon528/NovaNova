import re
from typing import Any

from app.document_intelligence.ast.models import ASTNode, DocumentAST

_PLACEHOLDER_RE = re.compile(
    r"^\s*(\[[^\]]+\]|\{[^}]+\}|<[^>]+>|TODO|TBD|…|\.{3})\s*$",
    re.IGNORECASE,
)
_BRACKET_PLACEHOLDER_RE = re.compile(r"\[[^\]]{2,}\]")


def count_placeholders(document_ast: DocumentAST | None) -> int:
    if document_ast is None:
        return 0
    return _count_node(document_ast.root)


def list_placeholder_locations(document_ast: DocumentAST | None) -> list[str]:
    if document_ast is None:
        return []
    locations: list[str] = []
    _collect_locations(document_ast.root, "root", locations)
    return locations


def has_placeholders(document_ast: DocumentAST | None) -> bool:
    return count_placeholders(document_ast) > 0


def is_placeholder_text(text: str | None) -> bool:
    if text is None:
        return False
    stripped = text.strip()
    if not stripped:
        return False
    if _PLACEHOLDER_RE.match(stripped):
        return True
    # Common structural placeholders embedded in short lines
    if len(stripped) <= 80 and _BRACKET_PLACEHOLDER_RE.search(stripped):
        return True
    return False


def _count_node(node: ASTNode) -> int:
    total = 1 if is_placeholder_text(node.content) else 0
    for child in node.children:
        total += _count_node(child)
    return total


def _collect_locations(node: ASTNode, path: str, out: list[str]) -> None:
    if is_placeholder_text(node.content):
        out.append(path)
    for index, child in enumerate(node.children):
        _collect_locations(child, f"{path}.children[{index}]", out)


def ast_to_dict(document_ast: DocumentAST) -> dict[str, Any]:
    return document_ast.model_dump(mode="json")
