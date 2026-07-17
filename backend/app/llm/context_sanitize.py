"""Strip binary / oversized fields before dumping context into LLM text prompts."""

from __future__ import annotations

from typing import Any

_OMIT_KEYS = frozenset(
    {
        "image_b64",
        "file_bytes",
        "_inline_bytes",
        "bytes",
        "raw_bytes",
        "payload",
    }
)


def sanitize_context_for_llm(value: Any, *, _depth: int = 0) -> Any:
    """Return a copy safe to stringify into prompts (no base64 image blobs)."""
    if _depth > 12:
        return "<truncated>"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in _OMIT_KEYS:
                size = len(item) if isinstance(item, (str, bytes, bytearray)) else "?"
                out[key] = f"<{key} omitted, {size} bytes>"
                continue
            out[key] = sanitize_context_for_llm(item, _depth=_depth + 1)
        return out
    if isinstance(value, list):
        # Avoid dumping huge lists of binary-ish dicts in full.
        if len(value) > 40:
            head = [sanitize_context_for_llm(item, _depth=_depth + 1) for item in value[:20]]
            return head + [f"<… {len(value) - 20} more items>"]
        return [sanitize_context_for_llm(item, _depth=_depth + 1) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return f"<bytes omitted, {len(value)}>"
    if isinstance(value, str) and len(value) > 20_000:
        return value[:20_000] + f"\n<… truncated, total {len(value)} chars>"
    return value
