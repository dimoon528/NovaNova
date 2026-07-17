"""Manager-side guardrails for Executive decisions (document-first, blocker-only ask)."""

from __future__ import annotations

import re
from typing import Any

from app.agents.decision.models import DecisionType

_ANALYSIS_GOAL = re.compile(
    r"(анализ|конкурент|исследован|обзор\s+рынк|benchmark|research)",
    re.IGNORECASE,
)


def apply_manager_guardrails(
    understanding: dict[str, Any],
    decision: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Ask only with named blockers; otherwise prefer action over interrogation."""
    understanding, decision = prefer_research_for_analysis(understanding, decision)

    action = decision.get("action")
    if action != DecisionType.ASK_CLARIFICATION.value:
        return understanding, decision

    blockers = [
        str(item).strip()
        for item in (understanding.get("missing_information") or [])
        if str(item).strip()
    ]
    if blockers:
        return {**understanding, "missing_information": blockers}, decision

    caps = [c for c in (understanding.get("required_capabilities") or []) if str(c).strip()]
    if caps:
        return (
            {**understanding, "missing_information": [], "next_action": "execute"},
            {
                **decision,
                "action": DecisionType.EXECUTE.value,
                "clarification_question": None,
                "reasoning": (
                    f"{decision.get('reasoning') or ''} "
                    "(guardrail: ASK without blockers → EXECUTE)"
                ).strip(),
            },
        )

    return (
        {**understanding, "missing_information": [], "next_action": "respond"},
        {
            **decision,
            "action": DecisionType.RESPOND.value,
            "clarification_question": None,
            "response_message": decision.get("response_message")
            or decision.get("clarification_question")
            or "Могу помочь с документом или ответить на вопрос — уточните задачу.",
            "reasoning": (
                f"{decision.get('reasoning') or ''} "
                "(guardrail: ASK without blockers → RESPOND)"
            ).strip(),
        },
    )


def prefer_research_for_analysis(
    understanding: dict[str, Any],
    decision: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Analysis / competitor goals must research before writing a document."""
    action = str(decision.get("action") or "")
    if action in {
        DecisionType.RESPOND.value,
        DecisionType.ASK_CLARIFICATION.value,
        DecisionType.RESEARCH_FIRST.value,
    }:
        return understanding, decision

    blob = " ".join(
        [
            str(understanding.get("goal") or ""),
            str(understanding.get("summary") or ""),
            " ".join(str(c) for c in (understanding.get("required_capabilities") or [])),
        ]
    )
    if not _ANALYSIS_GOAL.search(blob):
        return understanding, decision

    caps = [c for c in (understanding.get("required_capabilities") or []) if str(c).strip()]
    if "research" not in caps:
        caps = ["research", *caps]
    else:
        caps = ["research", *[c for c in caps if c != "research"]]

    return (
        {
            **understanding,
            "required_capabilities": caps,
            "next_action": "research_first",
        },
        {
            **decision,
            "action": DecisionType.RESEARCH_FIRST.value,
            "reasoning": (
                f"{decision.get('reasoning') or ''} "
                "(guardrail: analysis goal → RESEARCH_FIRST)"
            ).strip(),
        },
    )


def ensure_research_first_capabilities(
    understanding: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    """RESEARCH_FIRST → research capability first in the list for the planner."""
    action = decision.get("action")
    if action != DecisionType.RESEARCH_FIRST.value:
        return understanding
    caps = list(understanding.get("required_capabilities") or [])
    if "research" not in caps:
        caps = ["research", *caps]
    else:
        caps = ["research", *[c for c in caps if c != "research"]]
    return {**understanding, "required_capabilities": caps}
