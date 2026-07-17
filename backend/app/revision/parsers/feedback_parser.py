from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.quality.models import IssueSeverity, QualityIssue
from app.revision.models import RevisionRequest

_INTENT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("volume", ("короче", "меньше", "кратко", "без воды", "сжат", "shorter", "brief", "concise", "less text")),
    ("volume_expand", ("длиннее", "подробн", "больше детал", "разверн", "expand", "more detail")),
    ("tone", ("тон", "формальн", "дружелюб", "уверенн", "мягче", "жёстче", "жестче", "tone")),
    ("style", ("стиль", "без канцеляр", "проще", "живым языком", "style")),
    ("structure", ("структур", "раздел", "блок", "порядок", "перестав", "заголов", "structure", "section")),
    ("facts", ("факт", "цифр", "данн", "неверн", "исправь", "ошибк", "уточн", "facts", "numbers")),
    ("benefits", ("выгод", "польз", "ценност", "результат", "benefit")),
    (
        "language",
        (
            "английск",
            "english",
            "русск",
            "язык",
            "переведи",
            "translate",
            "only russian",
            "без англ",
            "не используй",
        ),
    ),
)


@dataclass
class RevisionIntent:
    categories: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    raw_feedback: str = ""

    def to_metadata(self) -> dict[str, Any]:
        return {
            "revision_intents": self.categories,
            "revision_suggestions": self.suggestions,
        }


def classify_revision_intent(feedback: str | None) -> RevisionIntent:
    """Map free-form feedback to change categories — not a full rewrite plan."""
    if not feedback or not feedback.strip():
        return RevisionIntent()

    text = feedback.strip()
    lowered = text.lower()
    categories: list[str] = []
    suggestions: list[str] = [text]

    for category, tokens in _INTENT_RULES:
        if any(token in lowered for token in tokens):
            if category == "volume_expand":
                categories.append("volume")
                suggestions.append("Expand incomplete sections with concrete detail")
            elif category == "volume":
                categories.append("volume")
                suggestions.append("Reduce volume; remove fluff; keep benefits")
            elif category == "tone":
                categories.append("tone")
                suggestions.append("Adjust tone as requested")
            elif category == "style":
                categories.append("style")
                suggestions.append("Adjust writing style as requested")
            elif category == "structure":
                categories.append("structure")
                suggestions.append("Adjust structure/sections as requested")
            elif category == "facts":
                categories.append("facts")
                suggestions.append("Correct or update facts as requested")
            elif category == "benefits":
                categories.append("facts")
                suggestions.append("Emphasize client benefits and outcomes")
            elif category == "language":
                categories.append("language")
                suggestions.append(
                    "Use Russian only in all headings and body text; remove or translate English"
                )

    if not categories:
        categories = ["general"]
        suggestions.append("Apply user feedback without rewriting unrelated sections")

    # de-dupe categories preserving order
    seen: set[str] = set()
    unique_cats = []
    for cat in categories:
        if cat not in seen:
            seen.add(cat)
            unique_cats.append(cat)

    seen_s: set[str] = set()
    unique_s: list[str] = []
    for item in suggestions:
        key = item.lower()
        if key not in seen_s:
            seen_s.add(key)
            unique_s.append(item)

    return RevisionIntent(categories=unique_cats, suggestions=unique_s, raw_feedback=text)


def parse_user_feedback(feedback: str | None) -> list[str]:
    """Parse free-form user feedback into suggested change hints."""
    return classify_revision_intent(feedback).suggestions


def build_revision_request_from_review(
    *,
    issues: list[QualityIssue] | list[dict[str, Any]],
    suggested_changes: list[str] | None = None,
    source_artifact_id: UUID | str | None = None,
    user_feedback: str | None = None,
    revision_count: int = 0,
    metadata: dict[str, Any] | None = None,
) -> RevisionRequest:
    normalized_issues: list[QualityIssue] = []
    for issue in issues:
        if isinstance(issue, QualityIssue):
            normalized_issues.append(issue)
        else:
            severity_raw = str(issue.get("severity", IssueSeverity.MINOR.value)).lower()
            try:
                severity = IssueSeverity(severity_raw)
            except ValueError:
                severity = IssueSeverity.MINOR
            normalized_issues.append(
                QualityIssue(
                    category=str(issue.get("category", "general")),
                    description=str(issue.get("description", "")),
                    severity=severity,
                    location=issue.get("location"),
                )
            )

    intent = classify_revision_intent(user_feedback)
    changes = list(suggested_changes or []) + intent.suggestions
    meta = {**(metadata or {}), **intent.to_metadata()}

    return RevisionRequest(
        source_artifact_id=source_artifact_id,
        issues=normalized_issues,
        suggested_changes=changes,
        user_feedback=user_feedback,
        revision_count=revision_count,
        metadata=meta,
    )
