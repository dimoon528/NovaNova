"""Stage 3: Executive Intelligence — manager outcomes, one pass, blocker-only ask."""

from __future__ import annotations

from typing import Any

import pytest

from app.agents.decision.models import AgentDecision, DecisionType
from app.agents.executive.models import AgentUnderstanding, ExecutiveAgentResult
from app.agents.executive.guardrails import apply_manager_guardrails
from app.agents.executive.node import ExecutiveAgentNode, _ensure_research_first_capabilities

# Compat alias used by stage-3 tests
_apply_manager_guardrails = apply_manager_guardrails
from app.agents.executive.prompt import EXECUTIVE_SYSTEM_PROMPT
from app.agents.intent.policy import is_chat_decision, is_task_decision
from app.planning.policies.execution_policy import requires_approval, should_plan


def test_decision_types_include_research_first() -> None:
    assert DecisionType.RESEARCH_FIRST.value == "RESEARCH_FIRST"
    assert is_task_decision("RESEARCH_FIRST")
    assert is_chat_decision("ASK_CLARIFICATION")
    assert not is_chat_decision("RESEARCH_FIRST")


def test_approval_only_for_create_plan() -> None:
    assert requires_approval("CREATE_PLAN") is True
    assert requires_approval("EXECUTE") is False
    assert requires_approval("RESEARCH_FIRST") is False
    assert should_plan("RESEARCH_FIRST") is True
    assert should_plan("EXECUTE") is True


def test_executive_prompt_is_document_manager() -> None:
    text = EXECUTIVE_SYSTEM_PROMPT.lower()
    assert "document" in text or "документ" in text.lower() or "deliverable" in text
    assert "research_first" in text
    assert "blocker" in text or "blockers" in text
    assert "keyword router" in text or "not a keyword" in text


def test_analysis_goal_forces_research_first() -> None:
    understanding = {
        "goal": "Сделай анализ для Сбера",
        "summary": "анализ клиента",
        "required_capabilities": ["document_generation"],
        "missing_information": [],
        "next_action": "execute",
    }
    decision = {"action": "EXECUTE", "reasoning": "clear goal"}
    updated_u, updated_d = _apply_manager_guardrails(understanding, decision)
    assert updated_d["action"] == "RESEARCH_FIRST"
    assert updated_u["required_capabilities"][0] == "research"


def test_ask_without_blockers_becomes_execute() -> None:
    understanding = {
        "goal": "Сделай КП",
        "summary": "КП",
        "required_capabilities": ["document_generation"],
        "missing_information": [],
        "next_action": "ask",
    }
    decision = {
        "action": "ASK_CLARIFICATION",
        "reasoning": "want more detail",
        "clarification_question": "Какой клиент?",
    }
    updated_u, updated_d = _apply_manager_guardrails(understanding, decision)
    assert updated_d["action"] == "EXECUTE"
    assert updated_d["clarification_question"] is None
    assert updated_u["next_action"] == "execute"


def test_ask_with_blockers_stays_ask() -> None:
    understanding = {
        "goal": "Сделай КП",
        "summary": "КП",
        "required_capabilities": ["document_generation"],
        "missing_information": ["неизвестен клиент и продукт"],
        "next_action": "ask",
    }
    decision = {
        "action": "ASK_CLARIFICATION",
        "reasoning": "blocker",
        "clarification_question": "Для какого клиента и продукта?",
    }
    updated_u, updated_d = _apply_manager_guardrails(understanding, decision)
    assert updated_d["action"] == "ASK_CLARIFICATION"
    assert updated_u["missing_information"] == ["неизвестен клиент и продукт"]


def test_research_first_puts_research_capability_first() -> None:
    understanding = {
        "goal": "КП по рынку",
        "summary": "need facts",
        "required_capabilities": ["document_generation"],
        "missing_information": [],
        "next_action": "research_first",
    }
    decision = {"action": "RESEARCH_FIRST"}
    updated = _ensure_research_first_capabilities(understanding, decision)
    assert updated["required_capabilities"][0] == "research"
    assert "document_generation" in updated["required_capabilities"]


@pytest.mark.asyncio
async def test_executive_node_uses_seed_without_second_llm() -> None:
    class BoomAgent:
        async def analyze(self, state):
            raise AssertionError("second Executive analyze must not run when seeded")

    node = ExecutiveAgentNode(BoomAgent())  # type: ignore[arg-type]
    state = {
        "execution_id": "e1",
        "trace_id": "t1",
        "user_input": "Сделай КП",
        "metadata": {
            "executive_decision_seed": {
                "action": "EXECUTE",
                "reasoning": "clear goal",
                "response_message": None,
                "clarification_question": None,
            },
            "executive_understanding_seed": {
                "goal": "Сделай КП",
                "summary": "КП",
                "required_capabilities": ["document_generation"],
                "missing_information": [],
                "next_action": "execute",
            },
        },
    }
    update = await node(state)
    assert update["decision"]["action"] == "EXECUTE"
    assert update["metadata"]["executive_pass"] == "seeded"
    assert update["understanding"]["goal"] == "Сделай КП"


@pytest.mark.asyncio
async def test_telegram_task_seeds_executive_once() -> None:
    from app.adapters.telegram.models import TelegramExecutionRequest
    from app.adapters.telegram.conversation_store import TelegramConversationStore
    from app.adapters.telegram.sender import InMemoryTelegramSender
    from app.adapters.telegram.session import TelegramSessionManager
    from app.workspace.manager import WorkspaceManager
    from app.workspace.repositories.workspace_repository import InMemoryWorkspaceRepository
    from app.workspace.service import WorkspaceService
    from tests.test_telegram_product_ux import StreamableFakeRuntime, build_flow

    class CountingExecutive:
        def __init__(self) -> None:
            self.calls = 0

        async def analyze(self, state) -> ExecutiveAgentResult:
            self.calls += 1
            return ExecutiveAgentResult(
                understanding=AgentUnderstanding(
                    goal=state.get("user_input", ""),
                    summary="task",
                    required_capabilities=["document_generation"],
                    next_action="execute",
                ),
                decision=AgentDecision(
                    action=DecisionType.EXECUTE,
                    reasoning="clear",
                ),
            )

    class CapturingRuntime(StreamableFakeRuntime):
        def __init__(self) -> None:
            super().__init__(final_state={"execution_id": "exec-1", "status": "completed"})
            self.last_metadata: dict[str, Any] | None = None

        async def stream(self, user_input: str, *, trace_id=None, context=None, metadata=None):
            self.last_metadata = dict(metadata or {})
            async for event in super().stream(
                user_input, trace_id=trace_id, context=context, metadata=metadata
            ):
                yield event

    workspace = WorkspaceService(WorkspaceManager(InMemoryWorkspaceRepository()))
    session_manager = TelegramSessionManager(workspace_service=workspace)
    sender = InMemoryTelegramSender()
    conversation_store = TelegramConversationStore()
    runtime = CapturingRuntime()
    executive = CountingExecutive()
    flow = build_flow(runtime, session_manager, sender, conversation_store, continuation=None)
    flow._executive_agent = executive  # type: ignore[assignment]

    await flow.handle_message(
        TelegramExecutionRequest(
            user_input="Сделай презентацию",
            telegram_user_id=1,
            telegram_chat_id=2,
            telegram_message_id=3,
        )
    )

    assert executive.calls == 1
    assert runtime.last_metadata is not None
    assert runtime.last_metadata.get("executive_decision_seed", {}).get("action") == "EXECUTE"
    assert runtime.last_metadata.get("executive_understanding_seed", {}).get("goal") == "Сделай презентацию"
