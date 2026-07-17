"""Resolve which BrandProfile to use for write/render."""

from __future__ import annotations

from typing import Any

from app.brand_style.models import BrandProfile


def coerce_brand_profile(raw: Any) -> BrandProfile | None:
    if raw is None:
        return None
    if isinstance(raw, BrandProfile):
        return raw
    try:
        return BrandProfile.model_validate(raw)
    except Exception:
        return None


def resolve_brand_profile(
    *,
    payload: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> BrandProfile | None:
    """Prefer attachment source style on rewrite; otherwise payload → context → agency."""
    payload = payload or {}
    context = context or {}
    extensions = context.get("extensions") if isinstance(context.get("extensions"), dict) else {}
    rewrite = bool(
        payload.get("attachment_rewrite")
        or context.get("attachment_rewrite")
        or payload.get("source_brand_profile")
        or context.get("source_brand_profile")
    )

    if rewrite:
        candidates = (
            payload.get("brand_profile"),
            payload.get("source_brand_profile"),
            context.get("brand_profile"),
            context.get("source_brand_profile"),
            extensions.get("agency_brand_profile"),
        )
    else:
        candidates = (
            payload.get("brand_profile"),
            context.get("brand_profile"),
            extensions.get("agency_brand_profile"),
        )

    for raw in candidates:
        profile = coerce_brand_profile(raw)
        if profile is not None:
            return profile
    return None
