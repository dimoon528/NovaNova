import json
from uuid import uuid4

import pytest

from app.agent_runtime.checkpoint.manager import InMemoryCheckpointManager
from app.agent_runtime.runtime import AgentRuntime, build_executive_graph
from app.agent_runtime.state.models import create_initial_state
from app.agents.executive.models import AgentUnderstanding
from app.core.config import Settings
from app.planning.executor import TaskExecutor
from app.planning.models import (
    ApprovalStatus,
    PlanStep,
    PlanStatus,
    StepStatus,
    TaskExecutionStatus,
    TaskPlan,
)
from app.quality.gate import QualityGate
from app.quality.nodes.quality_gate_node import QualityGateNode
from app.quality.reviewer import ReviewerAgent
from app.planning.nodes.executor_node import ExecutorNode
from app.planning.nodes.planner_node import PlannerNode
from app.planning.parsers.plan_parser import parse_task_plan
from app.planning.planner import TaskPlanner
from app.planning.policies.execution_policy import requires_approval, should_plan, should_retry_step
from app.skills.models import Capability
from app.skills.registry import create_capability_registry
from tests.llm_fixtures import creation_ast_json as _creation_ast_json
from tests.llm_fixtures import executive_json as _executive_json
from tests.llm_fixtures import mock_gateway as _mock_gateway
from tests.llm_fixtures import plan_json as _plan_json
from tests.llm_fixtures import review_json as _review_json


@pytest.fixture
def settings() -> Settings:
    return Settings(skills_enabled=True)


def test_parse_task_plan_with_dependencies() -> None:
    plan = parse_task_plan(_plan_json())
    assert plan.goal == "test goal"
    assert len(plan.steps) == 2
    assert plan.steps[1].dependencies == [plan.steps[0].id]


def test_should_plan_policy() -> None:
    assert should_plan("CREATE_PLAN") is True
    assert should_plan("EXECUTE") is True
    assert should_plan("RESEARCH_FIRST") is True
    assert should_plan("RESPOND") is False


def test_requires_approval_policy() -> None:
    assert requires_approval("CREATE_PLAN") is True
    assert requires_approval("EXECUTE") is False
    assert requires_approval("RESEARCH_FIRST") is False
    assert requires_approval("RESPOND") is False


def test_retry_policy() -> None:
    step = PlanStep(description="test", capability="document_analysis", status=StepStatus.FAILED)
    assert should_retry_step(step, 1) is True
    assert should_retry_step(step, 3) is False


@pytest.mark.asyncio
async def test_task_planner_creates_plan(settings: Settings) -> None:
    gateway, _ = _mock_gateway(settings, _plan_json(goal="Подготовить КП"))
    planner = TaskPlanner(gateway)
    understanding = AgentUnderstanding(
        goal="Подготовить КП для клиента",
        summary="Нужно коммерческое предложение",
        required_capabilities=["document_generation"],
        missing_information=["данные клиента"],
        next_action="create_plan",
    )

    plan = await planner.create_plan(
        understanding=understanding,
        execution_context={"user_input": "Подготовь КП"},
        available_capabilities=[
            Capability(name="document_generation", description="Создание документов", category="document"),
            Capability(name="document_analysis", description="Анализ документов", category="document"),
        ],
    )

    assert plan.status == PlanStatus.READY
    assert len(plan.steps) == 2
    assert plan.steps[0].capability == "document_analysis"


@pytest.mark.asyncio
async def test_task_planner_forces_document_generation_for_attachments(settings: Settings) -> None:
    gateway, provider = _mock_gateway(settings, _plan_json(goal="should not be used"))
    planner = TaskPlanner(gateway)
    understanding = AgentUnderstanding(
        goal="переделай под Яндекс",
        summary="Адаптировать отчёт",
        required_capabilities=["document_creation"],
        missing_information=[],
        next_action="execute",
    )

    plan = await planner.create_plan(
        understanding=understanding,
        execution_context={
            "user_input": "переделай под Яндекс",
            "attached_documents": [{"title": "r.pdf", "text": "Отчёт"}],
        },
        available_capabilities=[
            Capability(
                name="document_generation",
                description="Создание документов",
                category="document",
            ),
            Capability(
                name="document_analysis",
                description="Анализ документов",
                category="document",
            ),
        ],
    )

    assert plan.status == PlanStatus.READY
    assert len(plan.steps) == 1
    assert plan.steps[0].capability == "document_generation"
    assert provider.calls == []


@pytest.mark.asyncio
async def test_task_planner_forces_multi_deliverable_steps(settings: Settings) -> None:
    gateway, provider = _mock_gateway(settings, _plan_json(goal="should not be used"))
    planner = TaskPlanner(gateway)
    understanding = AgentUnderstanding(
        goal="сделай свот и кп для сбера",
        summary="Два документа",
        required_capabilities=["document_generation"],
        missing_information=[],
        next_action="execute",
    )

    plan = await planner.create_plan(
        understanding=understanding,
        execution_context={
            "user_input": "сделай свот и кп для сбера",
            "client_name": "Сбер",
            "deliverable_kinds": ["swot", "commercial_proposal"],
        },
        available_capabilities=[
            Capability(
                name="document_generation",
                description="Создание документов",
                category="document",
            ),
        ],
    )

    assert plan.status == PlanStatus.READY
    assert len(plan.steps) == 2
    assert [s.parameters.get("deliverable_kind") for s in plan.steps] == [
        "swot",
        "commercial_proposal",
    ]
    assert all(s.capability == "document_generation" for s in plan.steps)
    assert all(not s.dependencies for s in plan.steps)
    assert provider.calls == []


@pytest.mark.asyncio
async def test_task_planner_forces_three_kinds_including_analysis(settings: Settings) -> None:
    gateway, provider = _mock_gateway(settings, _plan_json(goal="should not be used"))
    planner = TaskPlanner(gateway)
    understanding = AgentUnderstanding(
        goal="сделай кп, свот и анализ для сбера",
        summary="Три документа",
        required_capabilities=["document_generation"],
        missing_information=[],
        next_action="execute",
    )

    plan = await planner.create_plan(
        understanding=understanding,
        execution_context={
            "user_input": "сделай кп, свот и анализ для сбера",
            "client_name": "Сбер",
        },
        available_capabilities=[
            Capability(
                name="document_generation",
                description="Создание документов",
                category="document",
            ),
        ],
    )

    assert plan.status == PlanStatus.READY
    assert len(plan.steps) == 3
    assert [s.parameters.get("deliverable_kind") for s in plan.steps] == [
        "commercial_proposal",
        "swot",
        "analysis",
    ]
    assert provider.calls == []


def test_execution_context_for_orchestrator_prefers_metadata_ids() -> None:
    from app.planning.nodes.executor_node import _execution_context_for_orchestrator

    ctx = _execution_context_for_orchestrator(
        {
            "execution_context": {"user_input": "x"},
            "context": {},
            "metadata": {
                "client_id": "c1",
                "project_id": "p1",
                "business_client_id": "c1",
            },
        }
    )
    assert ctx["client_id"] == "c1"
    assert ctx["project_id"] == "p1"


def test_merge_skill_results_accumulates_artifact_ids() -> None:
    from app.planning.nodes.executor_node import _merge_skill_results

    plan = TaskPlan(
        goal="two docs",
        summary="two",
        steps=[
            PlanStep(
                description="swot",
                capability="document_generation",
                result={"render_result": {"artifact_id": "a1", "name": "SWOT.docx"}},
            ),
            PlanStep(
                description="kp",
                capability="document_generation",
                result={"render_result": {"artifact_id": "a2", "name": "KP.docx"}},
            ),
        ],
    )
    updates = _merge_skill_results(plan)
    assert updates["artifact_ids"] == ["a1", "a2"]
    assert len(updates["render_results"]) == 2
    assert updates["render_result"]["artifact_id"] == "a2"


@pytest.mark.asyncio
async def test_collect_deliverables_keeps_materialized_plan_steps() -> None:
    """Regression: materialize must not poison caller's `already` set before merge."""
    from datetime import datetime
    from types import SimpleNamespace
    from uuid import uuid4

    from app.adapters.telegram.continuation import TelegramArtifactDelivery
    from app.models.enums import ArtifactStatus
    from app.schemas.artifact import ArtifactRead
    import app.adapters.telegram.continuation as cont

    class FakeArtifactService:
        async def get_by_id(self, artifact_id):  # noqa: ANN001
            return ArtifactRead.model_validate(
                {
                    "id": artifact_id,
                    "client_id": uuid4(),
                    "project_id": uuid4(),
                    "name": f"{artifact_id}.docx",
                    "artifact_type": "generated_document",
                    "description": None,
                    "status": ArtifactStatus.COMPLETED,
                    "storage_path": f"path/{artifact_id}",
                    "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "size": 10,
                    "metadata_": {},
                    "created_by": None,
                    "created_at": datetime.now(),
                    "updated_at": datetime.now(),
                }
            )

    class FakeRenderService:
        def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002
            pass

        async def render_and_store(self, request):  # noqa: ANN001
            return SimpleNamespace(artifact_id=uuid4())

    delivery = TelegramArtifactDelivery(FakeArtifactService(), None)
    state = {
        "metadata": {"client_id": str(uuid4()), "project_id": str(uuid4())},
        "task_plan": {
            "steps": [
                {
                    "description": "КП",
                    "capability": "document_generation",
                    "parameters": {
                        "document_title": "КП Яндекс",
                        "deliverable_kind": "commercial_proposal",
                    },
                    "result": {
                        "document_ast": {
                            "id": str(uuid4()),
                            "root": {
                                "id": str(uuid4()),
                                "node_type": "document",
                                "content": "КП",
                                "children": [],
                            },
                        }
                    },
                },
                {
                    "description": "SWOT",
                    "capability": "document_generation",
                    "parameters": {"document_title": "SWOT Яндекс", "deliverable_kind": "swot"},
                    "result": {
                        "document_ast": {
                            "id": str(uuid4()),
                            "root": {
                                "id": str(uuid4()),
                                "node_type": "document",
                                "content": "SWOT",
                                "children": [],
                            },
                        }
                    },
                },
            ]
        },
    }

    original = cont.RenderArtifactService
    cont.RenderArtifactService = FakeRenderService  # type: ignore[misc,assignment]
    try:
        artifacts = await delivery.collect_deliverable_artifacts(state)
    finally:
        cont.RenderArtifactService = original  # type: ignore[misc]

    assert len(artifacts) == 2


@pytest.mark.asyncio
async def test_materialize_skips_intermediate_research_theatre_steps() -> None:
    """Do not turn research/create/fill steps into DOCX with English instruction names."""
    from datetime import datetime
    from types import SimpleNamespace
    from uuid import uuid4

    from app.adapters.telegram.continuation import TelegramArtifactDelivery
    from app.models.enums import ArtifactStatus
    from app.schemas.artifact import ArtifactRead
    import app.adapters.telegram.continuation as cont

    final_id = uuid4()

    class FakeArtifactService:
        async def get_by_id(self, artifact_id):  # noqa: ANN001
            return ArtifactRead.model_validate(
                {
                    "id": artifact_id,
                    "client_id": uuid4(),
                    "project_id": uuid4(),
                    "name": f"{artifact_id}.docx",
                    "artifact_type": "generated_document",
                    "description": None,
                    "status": ArtifactStatus.COMPLETED,
                    "storage_path": f"path/{artifact_id}",
                    "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "size": 10,
                    "metadata_": {},
                    "created_by": None,
                    "created_at": datetime.now(),
                    "updated_at": datetime.now(),
                }
            )

    class FakeRenderService:
        def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002
            pass

        async def render_and_store(self, request):  # noqa: ANN001
            return SimpleNamespace(artifact_id=final_id)

    def _ast(content: str) -> dict:
        return {
            "id": str(uuid4()),
            "root": {
                "id": str(uuid4()),
                "node_type": "document",
                "content": content,
                "children": [],
            },
        }

    delivery = TelegramArtifactDelivery(FakeArtifactService(), None)
    state = {
        "metadata": {
            "client_id": str(uuid4()),
            "project_id": str(uuid4()),
            "client_name": "ВК",
        },
        "task_plan": {
            "steps": [
                {
                    "description": "Research the specific topics and types of documents needed",
                    "capability": "research",
                    "result": {"document_ast": _ast("research notes")},
                },
                {
                    "description": "Create the structure for the documents based on research",
                    "capability": "document_creation",
                    "result": {"document_ast": _ast("outline")},
                },
                {
                    "description": "Fill the document structure with detailed text",
                    "capability": "document_writing",
                    "result": {"document_ast": _ast("body")},
                },
                {
                    "description": "Render final meeting brief",
                    "capability": "document_rendering",
                    "parameters": {"document_title": "Бриф для встречи с ВК"},
                    "result": {"document_ast": _ast("final")},
                },
            ]
        },
    }

    original = cont.RenderArtifactService
    cont.RenderArtifactService = FakeRenderService  # type: ignore[misc,assignment]
    try:
        artifacts = await delivery.collect_deliverable_artifacts(state)
    finally:
        cont.RenderArtifactService = original  # type: ignore[misc]

    assert len(artifacts) == 1
    assert artifacts[0]["id"] == str(final_id)


@pytest.mark.asyncio
async def test_task_executor_runs_steps(settings: Settings) -> None:
    registry = create_capability_registry(settings)
    plan = parse_task_plan(
        _plan_json(
            goal="Execute test",
            steps=[
                {"description": "Analyze data", "capability": "data_analysis", "dependencies": []},
                {
                    "description": "Analyze content",
                    "capability": "content_analysis",
                    "dependencies": [0],
                },
            ],
        )
    )
    executor = TaskExecutor()

    execution = await executor.execute(plan, registry)

    assert execution.status == TaskExecutionStatus.COMPLETED
    assert all(step.status == StepStatus.COMPLETED for step in plan.steps)
    assert execution.results["steps_completed"] == 2


@pytest.mark.asyncio
async def test_task_executor_handles_missing_capability(settings: Settings) -> None:
    registry = create_capability_registry(settings)
    plan = TaskPlan(
        goal="fail test",
        summary="missing capability",
        steps=[
            PlanStep(description="Unknown step", capability="nonexistent_capability"),
        ],
    )
    executor = TaskExecutor()

    execution = await executor.execute(plan, registry)

    assert execution.status == TaskExecutionStatus.FAILED
    assert plan.steps[0].status == StepStatus.FAILED


@pytest.mark.asyncio
async def test_executor_node_waiting_approval(settings: Settings) -> None:
    registry = create_capability_registry(settings)
    node = ExecutorNode(TaskExecutor(), registry)
    plan = parse_task_plan(_plan_json())

    state = create_initial_state(
        execution_id="exec-1",
        trace_id="trace-1",
        user_input="Подготовь КП",
    )
    state["task_plan"] = plan.model_dump(mode="json")
    state["decision"] = {"action": "CREATE_PLAN"}

    update = await node(state)

    assert update["status"] == "waiting_approval"
    assert update["task_execution"]["status"] == TaskExecutionStatus.WAITING_APPROVAL.value
    assert update["task_execution"]["approval"]["status"] == ApprovalStatus.PENDING_APPROVAL.value


@pytest.mark.asyncio
async def test_executor_node_with_auto_approve(settings: Settings) -> None:
    registry = create_capability_registry(settings)
    node = ExecutorNode(TaskExecutor(), registry)
    plan = parse_task_plan(
        _plan_json(
            steps=[
                {"description": "Analyze data", "capability": "data_analysis", "dependencies": []},
                {
                    "description": "Analyze content",
                    "capability": "content_analysis",
                    "dependencies": [0],
                },
            ]
        )
    )

    state = create_initial_state(
        execution_id="exec-1",
        trace_id="trace-1",
        user_input="Подготовь КП",
    )
    state["task_plan"] = plan.model_dump(mode="json")
    state["decision"] = {"action": "EXECUTE"}
    state["metadata"] = {"auto_approve": True}

    update = await node(state)

    assert update["status"] == "executed"
    assert update["task_execution"]["status"] == TaskExecutionStatus.COMPLETED.value


@pytest.mark.asyncio
async def test_planner_node_skips_for_respond(settings: Settings) -> None:
    registry = create_capability_registry(settings)
    gateway, _ = _mock_gateway(settings, _plan_json())
    node = PlannerNode(TaskPlanner(gateway), registry)

    state = create_initial_state(
        execution_id="exec-1",
        trace_id="trace-1",
        user_input="Привет",
    )
    state["decision"] = {"action": "RESPOND"}
    state["understanding"] = {
        "goal": "greet",
        "summary": "greeting",
        "required_capabilities": [],
        "missing_information": [],
        "next_action": "respond",
    }

    update = await node(state)
    assert update["status"] == "planning_skipped"
    assert update["task_plan"] is None


@pytest.mark.asyncio
async def test_quality_gate_node(settings: Settings) -> None:
    gateway, _ = _mock_gateway(settings, _review_json())
    node = QualityGateNode(QualityGate(ReviewerAgent(gateway)))
    state = create_initial_state(
        execution_id="exec-1",
        trace_id="trace-1",
        user_input="test",
    )
    state["decision"] = {"action": "EXECUTE"}
    state["understanding"] = {"goal": "test document"}
    state["document_ast"] = {
        "root": {
            "node_type": "document",
            "children": [
                {
                    "node_type": "section",
                    "children": [{"node_type": "heading", "content": "Title", "children": []}],
                }
            ],
        },
        "node_count": 3,
    }
    state["render_result"] = {"metadata": {"format": "docx"}, "status": "COMPLETED"}

    update = await node(state)
    assert update["quality_check"]["passed"] is True
    assert update["review_result"]["status"] == "PASS"
    assert update["result"]["review_result"]["status"] == "PASS"


@pytest.mark.asyncio
async def test_langgraph_planning_integration(settings: Settings) -> None:
    registry = create_capability_registry(settings)
    gateway, _ = _mock_gateway(
        settings,
        _executive_json(
            goal="Подготовить КП",
            summary="Коммерческое предложение",
            action="EXECUTE",
            required_capabilities=["data_analysis", "content_analysis"],
            next_action="execute",
        ),
        _plan_json(
            goal="Подготовить КП для клиента",
            steps=[
                {"description": "Analyze data", "capability": "data_analysis", "dependencies": []},
                {
                    "description": "Analyze content",
                    "capability": "content_analysis",
                    "dependencies": [0],
                },
            ],
        ),
        _review_json(summary="Plan execution meets the goal"),
    )
    runtime = AgentRuntime(
        graph=build_executive_graph(gateway, capability_registry=registry),
        checkpoint_manager=InMemoryCheckpointManager(),
    )

    result = await runtime.execute(
        "Подготовь КП для клиента",
        metadata={"auto_approve": True},
    )

    assert result["task_plan"] is not None
    assert result["progress"] == 100.0
    assert len(result["task_plan"]["steps"]) == 2
    assert result["execution_graph"] is not None
    assert result["execution_state"] is not None
    assert result["progress"] == 100.0
    assert result["quality_check"]["passed"] is True
    assert result["review_result"]["status"] == "PASS"
    assert result["result"]["task_plan"]["goal"] == "Подготовить КП для клиента"
