"""Helpers for language-only revision feedback."""

from __future__ import annotations

import re
from typing import Any

from app.document_intelligence.ast.excerpt import document_excerpt

_LANGUAGE_FEEDBACK = re.compile(
    r"(английск|english|русск|язык|переведи|translate|only\s+russian|без\s+англ|не\s+используй)",
    re.IGNORECASE,
)


def is_language_revision_feedback(feedback: str | None) -> bool:
    return bool(_LANGUAGE_FEEDBACK.search(feedback or ""))


def ast_has_substantial_latin(document_ast: dict[str, Any] | None, *, threshold: float = 0.12) -> bool:
    excerpt = document_excerpt(document_ast, max_chars=12000, line_limit=200)
    letters = [ch for ch in excerpt if ch.isalpha()]
    if len(letters) < 20:
        return False
    latin = sum(1 for ch in letters if ord(ch) < 128)
    return (latin / len(letters)) > threshold
