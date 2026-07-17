"""Stage 4: employee UX — human plan, progress phrases, approval resume."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.adapters.telegram.keyboard import approval_keyboard
from app.adapters.telegram.presenter import format_approval_message, format_telegram_progress
from app.agent_runtime.checkpoint.manager import InMemoryCheckpointManager
from app.agent_runtime.graph.edges import ROUTE_QUALITY, ROUTE_WAIT_APPROVAL, route_after_executor
from app.agent_runtime.runtime import AgentRuntime, build_executive_graph
from app.orchestration.progress_tracker import human_progress_title
from app.planning.policies.execution_policy import requires_approval
from app.skills.registry import create_capability_registry
from tests.llm_fixtures import executive_json, mock_gateway, plan_json, review_json


@pytest.fixture
def settings() -> Settings:
    return Settings(skills_enabled=True)


def test_approval_only_for_create_plan() -> None:
    assert requires_approval("CREATE_PLAN") is True
    assert requires_approval("EXECUTE") is False
    assert requires_approval("RESEARCH_FIRST") is False


def test_route_after_executor_stops_on_waiting_approval() -> None:
    assert route_after_executor({"status": "waiting_approval"}) == ROUTE_WAIT_APPROVAL
    assert route_after_executor({"status": "executed"}) == ROUTE_QUALITY


def test_approval_message_is_human() -> None:
    text = format_approval_message(
        {
            "steps": [
                {"description": "Исследование рынка", "capability": "research"},
                {"description": "Пишу документ", "capability": "document_writing"},
            ]
        }
    )
    assert "Предлагаю такой порядок" in text
    assert "Выполнить?" in text
    assert "document_writing" not in text
    assert approval_keyboard()["inline_keyboard"][0][0]["text"] == "✅ Выполнить"


def test_progress_shows_current_phrase_not_checklist() -> None:
    text = format_telegram_progress(
        {
            "lines": [
                {"title": "Изучаю материалы…", "status_icon": "✅", "status_label": "выполнено"},
                {"title": "Пишу документ…", "status_icon": "⏳", "status_label": "выполняется"},
            ]
        }
    )
    assert text == "Пишу документ…"
    assert "✅" not in text


def test_human_progress_prefers_capability_phrase() -> None:
    assert human_progress_title("document_writing", "document_writing") == "Пишу документ…"
    assert human_progress_title("Соберу бриф", "document_creation") == "Готовлю структуру документа…"
    assert "_" not in human_progress_title(None, "research")


@pytest.mark.asyncio
async def test_approve_resumes_checkpoint_without_replanning(settings) -> None:
    registry = create_capability_registry(settings)
    gateway, provider = mock_gateway(
        settings,
        executive_json(
            goal="КП",
            summary="КП",
            action="CREATE_PLAN",
            required_capabilities=["data_analysis"],
            next_action="create_plan",
        ),
        plan_json(
            goal="КП",
            steps=[
                {"description": "Analyze data", "capability": "data_analysis", "dependencies": []},
            ],
        ),
        review_json(summary="ok"),
    )
    manager = InMemoryCheckpointManager()
    runtime = AgentRuntime(
        graph=build_executive_graph(gateway, capability_registry=registry, checkpoint_manager=manager),
        checkpoint_manager=manager,
    )

    first = await runtime.execute("Сделай КП", metadata={})
    assert first["status"] == "waiting_approval"
    assert first.get("task_plan") is not None
    calls_after_plan = len(provider.calls)

    resumed = await runtime.resume(str(first["execution_id"]))

    assert resumed["status"] == "completed"
    assert resumed["execution_id"] == first["execution_id"]
    assert resumed.get("metadata", {}).get("resume_from_approval") is True
    assert resumed.get("metadata", {}).get("planner_pass") == "resumed"
    # Only quality review LLM after approve — not executive/planner again
    assert len(provider.calls) - calls_after_plan == 1
