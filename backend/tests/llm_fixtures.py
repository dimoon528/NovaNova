import json

from app.core.config import Settings
from app.llm.gateway import LLMGateway
from app.llm.models import LLMResponse
from tests.test_llm_gateway import MockProvider


def executive_json(
    *,
    goal: str,
    summary: str,
    action: str,
    required_capabilities: list[str] | None = None,
    missing_information: list[str] | None = None,
    next_action: str = "respond",
    response_message: str | None = None,
    clarification_question: str | None = None,
    reasoning: str = "test reasoning",
) -> str:
    payload = {
        "understanding": {
            "goal": goal,
            "summary": summary,
            "required_capabilities": required_capabilities or [],
            "missing_information": missing_information or [],
            "next_action": next_action,
        },
        "decision": {
            "action": action,
            "reasoning": reasoning,
            "response_message": response_message,
            "clarification_question": clarification_question,
        },
    }
    return json.dumps(payload, ensure_ascii=False)


def plan_json(
    *,
    goal: str = "test goal",
    summary: str = "test summary",
    steps: list[dict] | None = None,
) -> str:
    payload = {
        "goal": goal,
        "summary": summary,
        "required_capabilities": ["document_generation"],
        "steps": steps
        or [
            {"description": "Analyze materials", "capability": "document_analysis", "dependencies": []},
            {
                "description": "Generate document",
                "capability": "document_generation",
                "dependencies": [0],
            },
        ],
    }
    return json.dumps(payload, ensure_ascii=False)


def mock_gateway(settings: Settings, *responses: str) -> tuple[LLMGateway, MockProvider]:
    provider = MockProvider(responses=[LLMResponse(content=r, model="mock-model") for r in responses])
    return LLMGateway(provider, settings), provider


def creation_ast_json(
    *,
    status: str = "ready",
    document_type: str = "docx",
    title: str = "Client Document",
    missing_information: list[str] | None = None,
) -> str:
    if status == "incomplete":
        payload = {
            "status": "incomplete",
            "document_type": document_type,
            "missing_information": missing_information or ["нет данных клиента"],
            "metadata": {"title": title},
            "ast": None,
        }
        return json.dumps(payload, ensure_ascii=False)

    payload = {
        "status": "ready",
        "document_type": document_type,
        "missing_information": [],
        "metadata": {"title": title, "summary": "Universal document structure"},
        "ast": {
            "node_type": "document",
            "content": title,
            "attributes": {},
            "children": [
                {
                    "node_type": "section",
                    "content": "Introduction",
                    "attributes": {},
                    "children": [
                        {
                            "node_type": "heading",
                            "content": "Overview",
                            "attributes": {},
                            "children": [],
                        },
                        {
                            "node_type": "paragraph",
                            "content": "Клиент — B2B SaaS компания с фокусом на автоматизацию продаж.",
                            "attributes": {},
                            "children": [],
                        },
                    ],
                },
                {
                    "node_type": "section",
                    "content": "Details",
                    "attributes": {},
                    "children": [
                        {
                            "node_type": "heading",
                            "content": "Services",
                            "attributes": {},
                            "children": [],
                        },
                        {
                            "node_type": "paragraph",
                            "content": "Пакет включает стратегию, контент и медиаплан на 3 месяца.",
                            "attributes": {},
                            "children": [],
                        },
                    ],
                },
            ],
        },
    }
    return json.dumps(payload, ensure_ascii=False)


def review_json(
    *,
    status: str = "PASS",
    score: float = 0.9,
    summary: str = "Result meets the user goal",
    issues: list[dict] | None = None,
    recommendations: list[str] | None = None,
) -> str:
    payload = {
        "status": status,
        "score": score,
        "summary": summary,
        "issues": issues or [],
        "recommendations": recommendations or [],
        "metadata": {},
    }
    return json.dumps(payload, ensure_ascii=False)


def knowledge_json(
    *,
    items: list[dict] | None = None,
) -> str:
    payload = {
        "items": items
        or [
            {
                "title": "Client tone",
                "category": "preference",
                "content": "Client prefers concise formal language",
                "confidence": 0.8,
            },
            {
                "title": "Service focus",
                "category": "fact",
                "content": "Primary offering is digital marketing services",
                "confidence": 0.75,
            },
        ]
    }
    return json.dumps(payload, ensure_ascii=False)


def revision_json(
    *,
    status: str = "ready",
    summary: str = "Applied quality feedback",
    changes: list[str] | None = None,
    title: str = "Revised Document",
) -> str:
    payload = {
        "status": status,
        "summary": summary,
        "changes_applied": changes or ["Updated structure based on review feedback"],
        "update_ast": True,
        "needs_render": True,
        "ast": {
            "node_type": "document",
            "content": title,
            "attributes": {},
            "children": [
                {
                    "node_type": "section",
                    "content": "Revised Section",
                    "attributes": {},
                    "children": [
                        {
                            "node_type": "heading",
                            "content": "Improved Overview",
                            "attributes": {},
                            "children": [],
                        },
                        {
                            "node_type": "paragraph",
                            "content": "Мы усилили блок выгод и убрали лишние общие формулировки.",
                            "attributes": {},
                            "children": [],
                        },
                    ],
                }
            ],
        },
    }
    return json.dumps(payload, ensure_ascii=False)


def strategy_result_json(
    *,
    strategy_type: str = "marketing_strategy",
    summary: str = "Focus on a clear ICP and channel mix.",
) -> str:
    payload = {
        "type": strategy_type,
        "strategy_type": strategy_type,
        "summary": summary,
        "insights": [
            {
                "category": "audience",
                "title": "Target segment",
                "description": "SMB decision makers seeking faster go-to-market",
                "confidence": 0.82,
            },
            {
                "category": "market",
                "title": "Channel opportunity",
                "description": "Content + partnerships outperform broad paid alone",
                "confidence": 0.75,
            },
        ],
        "recommendations": [
            "Define ICP and messaging pillars",
            "Pilot two primary channels for 6 weeks",
            "Measure pipeline contribution weekly",
        ],
        "sections": [
            {"title": "Executive Summary", "paragraphs": [summary]},
            {"title": "Market Analysis", "paragraphs": ["Growing demand in SMB automation."]},
            {"title": "Strategy", "paragraphs": ["Prioritize ICP-fit channels and clear offers."]},
            {
                "title": "Recommendations",
                "paragraphs": [
                    "Define ICP and messaging pillars",
                    "Pilot two primary channels for 6 weeks",
                ],
            },
            {"title": "Next Steps", "paragraphs": ["Assign owners and launch pilot."]},
        ],
        "framework_data": {
            "goals": ["Increase qualified pipeline"],
            "channels": ["Content", "Partnerships"],
            "content": ["Case studies", "Short guides"],
            "metrics": ["MQLs", "Pipeline $"],
        },
        "metadata": {},
        "missing_information": [],
    }
    return json.dumps(payload, ensure_ascii=False)


def presentation_plan_json(
    *,
    title: str = "Sales Deck",
    goal: str = "Close the deal",
    presentation_type: str = "sales",
    audience: str = "Buyers",
) -> str:
    payload = {
        "title": title,
        "goal": goal,
        "audience": audience,
        "presentation_type": presentation_type,
        "type": presentation_type,
        "slides": [
            {
                "order": 0,
                "type": "title",
                "slide_type": "TITLE",
                "title": "Opening",
                "purpose": "Set context",
                "content_blocks": [{"kind": "paragraph", "text": "Welcome"}],
            },
            {
                "order": 1,
                "type": "problem",
                "slide_type": "PROBLEM",
                "title": "Current challenge",
                "purpose": "Name the pain",
                "content_blocks": [{"kind": "bullet", "text": "Fragmented process"}],
            },
            {
                "order": 2,
                "type": "solution",
                "slide_type": "SOLUTION",
                "title": "Our approach",
                "purpose": "Show the fix",
                "content_blocks": [{"kind": "bullet", "text": "Unified workflow"}],
            },
            {
                "order": 3,
                "type": "cta",
                "slide_type": "CTA",
                "title": "Next step",
                "purpose": "Ask for commitment",
                "content_blocks": [{"kind": "paragraph", "text": "Book a pilot"}],
            },
        ],
        "metadata": {},
    }
    return json.dumps(payload, ensure_ascii=False)


def research_interpretation_json(
    *,
    summary: str = "AI marketing market is growing with strong SMB demand.",
) -> str:
    payload = {
        "summary": summary,
        "findings": [
            {
                "title": "Market growth",
                "description": "Adoption of AI marketing tools is accelerating in SMB segments.",
                "source_urls": ["https://example.com/market"],
                "confidence": 0.82,
            }
        ],
        "insights": [
            {
                "category": "market",
                "title": "SMB adoption",
                "description": "Smaller teams prefer integrated AI assistants over point tools.",
                "importance": 0.8,
                "confidence": 0.78,
            }
        ],
        "recommendations": ["Focus on SMB workflows", "Pair content with partnerships"],
        "confidence": 0.8,
    }
    return json.dumps(payload, ensure_ascii=False)


def learning_rule_json(
    *,
    category: str = "writing_style",
    key: str = "introduction_length",
    value: str = "short",
    confidence: float = 0.8,
    should_learn: bool = True,
) -> str:
    payload = {
        "should_learn": should_learn,
        "confidence": confidence,
        "reason": "Durable style preference",
        "rule": {
            "category": category,
            "key": key,
            "value": value,
            "confidence": confidence,
            "scope": "client",
        },
    }
    return json.dumps(payload, ensure_ascii=False)
