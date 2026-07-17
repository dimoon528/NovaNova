from typing import Any

from pydantic import BaseModel, Field

from app.brand_style.models import BrandProfile
from app.document_intelligence.ast.models import DocumentAST


class ContentWriteRequest(BaseModel):
    user_goal: str
    document_ast: DocumentAST
    context: dict[str, Any] = Field(default_factory=dict)
    brand_profile: BrandProfile | None = None
    exemplars: list[dict[str, Any]] = Field(default_factory=list)
    learning_rules: list[Any] = Field(default_factory=list)
    document_type: str | None = None
    deliverable_kind: str | None = None
    requirements: list[str] = Field(default_factory=list)


class ContentWriteResult(BaseModel):
    document_ast: DocumentAST | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    placeholder_count_before: int = 0
    placeholder_count_after: int = 0
