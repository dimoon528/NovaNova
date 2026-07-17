"""Persist archive-derived brand profiles into Knowledge (and optional BrandProfileManager)."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from app.brand_style.models import BrandProfile
from app.brand_style.profile_manager import BrandProfileManager
from app.knowledge.manager import KnowledgeManager
from app.knowledge.models import KnowledgeItem

logger = logging.getLogger(__name__)


async def persist_brand_profile(
    *,
    knowledge_manager: KnowledgeManager | None,
    profile: BrandProfile | dict[str, Any],
    client_id: UUID | None = None,
    brand_manager: BrandProfileManager | None = None,
) -> KnowledgeItem | None:
    """Save brand as knowledge `brand_profile` + optional in-memory manager entry."""
    if isinstance(profile, dict):
        brand = BrandProfile.model_validate(profile)
    else:
        brand = profile

    if client_id is not None and brand.client_id is None:
        brand = brand.model_copy(update={"client_id": client_id})

    if brand_manager is not None:
        brand_manager.create_profile(brand)

    if knowledge_manager is None:
        return None

    item = KnowledgeItem(
        client_id=brand.client_id or client_id,
        title=f"Brand: {brand.name}",
        category="brand_profile",
        content=_brand_summary(brand),
        confidence=0.8,
        metadata={
            "kind": "brand_profile",
            "source": "agency_archive",
            "profile": brand.model_dump(mode="json"),
            "typography": brand.typography,
            "colors": brand.colors,
            "layout_rules": brand.layout_rules,
            "document_rules": brand.document_rules,
        },
    )
    saved = await knowledge_manager.add(item)
    logger.info("brand profile persisted to knowledge | id=%s client_id=%s", saved.id, saved.client_id)
    return saved


def _brand_summary(brand: BrandProfile) -> str:
    colors = brand.colors or {}
    typography = brand.typography or {}
    rules = brand.document_rules or {}
    return (
        f"Фирменный стиль «{brand.name}»: "
        f"primary={colors.get('primary', '—')}, "
        f"accent={colors.get('accent', '—')}, "
        f"heading={typography.get('heading_font', '—')}, "
        f"body={typography.get('body_font', '—')}, "
        f"tone={rules.get('tone', '—')}."
    )
