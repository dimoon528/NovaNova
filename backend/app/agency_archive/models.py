"""Agency archive models — structures/templates reverse-engineered from past docs."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class StructureTemplate(BaseModel):
    """Typical section order for a document type / niche (no Decision impact)."""

    id: UUID = Field(default_factory=uuid4)
    document_type: str = "document"
    niche: str | None = None
    sections: list[str] = Field(default_factory=list)
    source_title: str | None = None
    confidence: float = 0.7
    metadata: dict[str, Any] = Field(default_factory=dict)


class ArchiveIngestResult(BaseModel):
    processed: int = 0
    exemplars: int = 0
    templates: int = 0
    brands: int = 0
    warnings: list[str] = Field(default_factory=list)
    knowledge_ids: list[str] = Field(default_factory=list)
