import logging
from typing import Any

from app.agent_runtime.graph.nodes import BaseNode
from app.agent_runtime.state.models import AgentState
from app.agents.executive.agent import ExecutiveAgent
from app.agents.executive.guardrails import (
    apply_manager_guardrails,
    ensure_research_first_capabilities,
)
from app.agents.intent.policy import extract_chat_reply

logger = logging.getLogger(__name__)

EXECUTIVE_AGENT_NODE = "executive_agent"
DECISION_NODE = "decision"
CHAT_RESPONSE_NODE = "chat_response"

# Re-export for tests / callers that used private helpers on the node module.
_apply_manager_guardrails = apply_manager_guardrails
_ensure_research_first_capabilities = ensure_research_first_capabilities


class ExecutiveAgentNode:
    """LangGraph node: runs executive agent analysis via LLM Gateway (once per run)."""

    name = EXECUTIVE_AGENT_NODE

    def __init__(self, agent: ExecutiveAgent) -> None:
        self._agent = agent

    async def __call__(self, state: AgentState) -> dict[str, Any]:
        _log_node(state, self.name, "started")
        metadata = dict(state.get("metadata") or {})

        seeded = _seeded_decision(metadata)
        if seeded is not None:
            understanding, decision = seeded
            understanding, decision = apply_manager_guardrails(understanding, decision)
            understanding = ensure_research_first_capabilities(understanding, decision)
            update = {
                "current_step": self.name,
                "understanding": understanding,
                "decision": decision,
                "status": "analyzed",
                "metadata": {
                    **metadata,
                    "executive_pass": "seeded",
                },
            }
            _log_node({**state, **update}, self.name, "completed")
            return update

        result = await self._agent.analyze(state)
        understanding = result.understanding.model_dump()
        decision = result.decision.model_dump()
        understanding, decision = apply_manager_guardrails(understanding, decision)
        understanding = ensure_research_first_capabilities(understanding, decision)
        update = {
            "current_step": self.name,
            "understanding": understanding,
            "decision": decision,
            "status": "analyzed",
            "metadata": {
                **metadata,
                "executive_pass": "analyzed",
            },
        }
        _log_node({**state, **update}, self.name, "completed")
        return update


class DecisionNode(BaseNode):
    """Records the executive decision in workflow state without business routing."""

    name = DECISION_NODE

    def __call__(self, state: AgentState) -> dict[str, Any]:
        self._log_node(state, "started")
        decision = state.get("decision") or {}
        update = {
            "current_step": self.name,
            "status": "decided",
            "metadata": {
                **(state.get("metadata") or {}),
                "decision_action": decision.get("action"),
            },
        }
        self._log_node({**state, **update}, "completed")
        return update


class ChatResponseNode(BaseNode):
    """Completes conversational turns without planner/orchestration."""

    name = CHAT_RESPONSE_NODE

    def __call__(self, state: AgentState) -> dict[str, Any]:
        self._log_node(state, "started")
        decision = state.get("decision") or {}
        message = extract_chat_reply(decision)
        if not message:
            message = (state.get("understanding") or {}).get("summary") or "Привет! Чем могу помочь?"
        update = {
            "current_step": self.name,
            "status": "completed",
            "result": {
                "message": message,
                "decision": decision,
                "understanding": state.get("understanding"),
            },
            "quality_check": {
                "passed": True,
                "score": 1.0,
                "notes": "Conversational response",
                "issues": [],
            },
        }
        self._log_node({**state, **update}, "completed")
        return update


def _seeded_decision(metadata: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    understanding = metadata.get("executive_understanding_seed")
    decision = metadata.get("executive_decision_seed")
    if isinstance(understanding, dict) and isinstance(decision, dict) and decision.get("action"):
        return understanding, decision
    return None


def _log_node(state: AgentState, node_name: str, status: str) -> None:
    logger.info(
        "graph node execution | execution_id=%s trace_id=%s node_name=%s status=%s",
        state.get("execution_id", "-"),
        state.get("trace_id", "-"),
        node_name,
        status,
    )
