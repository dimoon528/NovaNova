"""Default agency brand profile (HERALD / NOVA) for writer + render.

Loads archive-extracted brand from Knowledge when available (Stage 6).
"""

from __future__ import annotations

from typing import Any

from app.brand_style.models import BrandProfile
from app.context.models import ContextRequest
from app.context.providers.base import ContextProvider
from app.knowledge.manager import KnowledgeManager


def default_agency_brand_profile(*, agent_name: str = "NOVA") -> BrandProfile:
    return BrandProfile(
        name=f"{agent_name} Agency Brand",
        typography={
            "heading_font": "Arial",
            "body_font": "Arial",
            "heading_size": 16,
            "body_size": 11,
        },
        colors={
            "primary": "#1A1A1A",
            "secondary": "#4A4A4A",
            "accent": "#C4A35A",
            "background": "#FFFFFF",
        },
        layout_rules={
            "margins_mm": {"top": 20, "bottom": 20, "left": 20, "right": 20},
            "line_spacing": 1.15,
        },
        document_rules={
            "tone": "senior_consultant",
            "voice": "clear, concrete, no fluff",
            "chrome": "HERALD",
        },
        visual_elements={},
        metadata={"source": "agency_default", "agent_name": agent_name},
    )


class AgencyBrandContextProvider(ContextProvider):
    """Injects agency brand into extensions; prefers archive brand_profile knowledge."""

    name = "agency_brand"

    def __init__(
        self,
        *,
        agent_name: str = "NOVA",
        knowledge_manager: KnowledgeManager | None = None,
    ) -> None:
        self._agent_name = agent_name
        self._knowledge = knowledge_manager

    async def fetch(self, request: ContextRequest) -> dict[str, Any]:
        profile = await self._load_archive_brand(request)
        if profile is None:
            profile = default_agency_brand_profile(agent_name=self._agent_name)
        dumped = profile.model_dump(mode="json")
        return {
            "brand_profile": dumped,
            "extensions": {"agency_brand_profile": dumped},
        }

    async def _load_archive_brand(self, request: ContextRequest) -> BrandProfile | None:
        if self._knowledge is None:
            return None
        items = await self._knowledge.search(
            client_id=request.client_id,
            category="brand_profile",
            limit=5,
        )
        if not items and request.client_id is not None:
            # Fall back to agency-wide brand profiles
            items = await self._knowledge.search(
                client_id=None,
                category="brand_profile",
                limit=5,
            )
        for item in items:
            meta = item.metadata or {}
            raw = meta.get("profile")
            if isinstance(raw, dict):
                try:
                    return BrandProfile.model_validate(raw)
                except Exception:
                    continue
            if meta.get("colors") or meta.get("typography"):
                return BrandProfile(
                    name=item.title or "Archive Brand",
                    client_id=item.client_id,
                    typography=dict(meta.get("typography") or {}),
                    colors=dict(meta.get("colors") or {}),
                    layout_rules=dict(meta.get("layout_rules") or {}),
                    document_rules=dict(meta.get("document_rules") or {}),
                    metadata={"source": "agency_archive_knowledge"},
                )
        return None
