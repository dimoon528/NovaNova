from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from langgraph.graph.state import CompiledStateGraph

from app.agent_runtime.checkpoint.manager import CheckpointManager, InMemoryCheckpointManager
from app.agent_runtime.exceptions import GraphExecutionError
from app.agent_runtime.graph.builder import GraphBuilder
from app.agent_runtime.graph.edges import wire_default_workflow, wire_executive_workflow
from app.agent_runtime.graph.nodes import FinishNode, InputNode
from app.agent_runtime.state.models import AgentState, create_initial_state
from app.agents.executive.agent import ExecutiveAgent
from app.agents.executive.node import ChatResponseNode, ExecutiveAgentNode
from app.context.builder import ContextBuilder, ContextBuilderNode, create_context_builder
from app.llm.gateway import LLMGateway, create_llm_gateway
from app.document_creation.creator import DocumentCreator
from app.document_creation.generators.ast_generator import DocumentASTGenerator
from app.document_creation.nodes.document_creation_node import DocumentCreationNode
from app.document_creation.nodes.document_render_node import DocumentRenderNode
from app.orchestration.nodes.orchestration_node import OrchestrationNode
from app.planning.executor import TaskExecutor
from app.planning.nodes.executor_node import ExecutorNode
from app.planning.nodes.planner_node import PlannerNode
from app.planning.planner import TaskPlanner
from app.quality.gate import QualityGate
from app.quality.nodes.quality_gate_node import QualityGateNode
from app.quality.reviewer import ReviewerAgent
from app.revision.agent import RevisionAgent
from app.revision.manager import RevisionManager
from app.revision.nodes.revision_node import RevisionNode
from app.skills.registry import CapabilityRegistry, create_capability_registry
from app.skills.resolver import SkillResolverNode

if TYPE_CHECKING:
    from app.learning.manager import LearningManager

logger = logging.getLogger(__name__)


def build_default_graph(checkpoint_manager: CheckpointManager | None = None) -> CompiledStateGraph:
    """Build the demo workflow: START → process_input → finish → END."""
    builder = GraphBuilder()
    builder.add_node(InputNode())
    builder.add_node(FinishNode())
    wire_default_workflow(builder)
    return builder.build(checkpoint_manager=checkpoint_manager)


def build_executive_graph(
    llm_gateway: LLMGateway,
    context_builder: ContextBuilder | None = None,
    capability_registry: CapabilityRegistry | None = None,
    checkpoint_manager: CheckpointManager | None = None,
    learning_manager: "LearningManager | None" = None,
    artifact_service: Any | None = None,
) -> CompiledStateGraph:
    """Build executive workflow with context, skills, and decision nodes."""
    registry = capability_registry or create_capability_registry()
    agent = ExecutiveAgent(llm_gateway, capability_registry=registry)
    planner = TaskPlanner(llm_gateway)
    document_creator = DocumentCreator(DocumentASTGenerator(llm_gateway))
    from app.presentation_design.designer import PresentationDesigner
    from app.presentation_design.planner import PresentationPlanner

    presentation_designer = PresentationDesigner(PresentationPlanner(llm_gateway))
    builder_instance = context_builder or create_context_builder()
    builder = GraphBuilder()
    builder.add_node(InputNode())
    builder.add_node(ContextBuilderNode(builder_instance))
    builder.add_node(ExecutiveAgentNode(agent))
    builder.add_node(ChatResponseNode())
    builder.add_node(SkillResolverNode(registry))
    builder.add_node(PlannerNode(planner, registry))
    builder.add_node(OrchestrationNode())
    builder.add_node(ExecutorNode(TaskExecutor(), registry))
    builder.add_node(DocumentCreationNode(document_creator, registry, presentation_designer))
    builder.add_node(DocumentRenderNode())
    builder.add_node(QualityGateNode(QualityGate(ReviewerAgent(llm_gateway))))
    builder.add_node(
        RevisionNode(
            RevisionManager(RevisionAgent(llm_gateway), artifact_service=artifact_service),
            learning_manager=learning_manager,
        )
    )
    wire_executive_workflow(builder)
    return builder.build(checkpoint_manager=checkpoint_manager)


def create_agent_runtime(
    checkpoint_manager: CheckpointManager | None = None,
    llm_gateway: LLMGateway | None = None,
    context_builder: ContextBuilder | None = None,
    capability_registry: CapabilityRegistry | None = None,
    learning_manager: "LearningManager | None" = None,
    artifact_service: Any | None = None,
) -> "AgentRuntime":
    manager = checkpoint_manager or InMemoryCheckpointManager()
    gateway = llm_gateway or create_llm_gateway()
    graph = build_executive_graph(
        checkpoint_manager=manager,
        llm_gateway=gateway,
        context_builder=context_builder,
        capability_registry=capability_registry,
        learning_manager=learning_manager,
        artifact_service=artifact_service,
    )
    return AgentRuntime(graph=graph, checkpoint_manager=manager)


class AgentRuntime:
    """LangGraph runtime: executes workflows without business logic."""

    def __init__(
        self,
        graph: CompiledStateGraph,
        checkpoint_manager: CheckpointManager,
    ) -> None:
        self._graph = graph
        self._checkpoint_manager = checkpoint_manager

    async def execute(
        self,
        user_input: str,
        *,
        trace_id: str | None = None,
        context: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AgentState:
        execution_id = uuid.uuid4().hex
        trace_id = trace_id or uuid.uuid4().hex[:16]
        state = create_initial_state(
            execution_id=execution_id,
            trace_id=trace_id,
            user_input=user_input,
            context=context,
            metadata=metadata,
        )

        logger.info(
            "graph execution started | execution_id=%s trace_id=%s status=started",
            execution_id,
            trace_id,
        )

        config = {"configurable": {"thread_id": execution_id}}

        try:
            result = await self._graph.ainvoke(state, config)
            final_state = _ensure_agent_state(result)
            self._checkpoint_manager.save(execution_id, final_state)
            logger.info(
                "graph execution completed | execution_id=%s trace_id=%s status=%s",
                execution_id,
                trace_id,
                final_state.get("status", "unknown"),
            )
            return final_state
        except Exception as exc:
            logger.error(
                "graph execution failed | execution_id=%s trace_id=%s status=failed error=%s",
                execution_id,
                trace_id,
                exc,
            )
            raise GraphExecutionError(
                f"Workflow execution failed: {exc}",
                execution_id=execution_id,
                trace_id=trace_id,
            ) from exc

    async def stream(
        self,
        user_input: str,
        *,
        trace_id: str | None = None,
        context: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        execution_id = uuid.uuid4().hex
        trace_id = trace_id or uuid.uuid4().hex[:16]
        state = create_initial_state(
            execution_id=execution_id,
            trace_id=trace_id,
            user_input=user_input,
            context=context,
            metadata=metadata,
        )

        logger.info(
            "graph stream started | execution_id=%s trace_id=%s status=started",
            execution_id,
            trace_id,
        )

        config = {"configurable": {"thread_id": execution_id}}

        try:
            async for event in self._graph.astream(state, config, stream_mode="updates"):
                yield event
        except Exception as exc:
            logger.error(
                "graph stream failed | execution_id=%s trace_id=%s status=failed error=%s",
                execution_id,
                trace_id,
                exc,
            )
            raise GraphExecutionError(
                f"Workflow stream failed: {exc}",
                execution_id=execution_id,
                trace_id=trace_id,
            ) from exc

    def save_checkpoint(self, execution_id: str, state: AgentState | dict[str, Any]) -> None:
        payload = dict(state)
        payload["execution_id"] = execution_id
        self._checkpoint_manager.save(execution_id, payload)

    def load_checkpoint(self, execution_id: str) -> AgentState | None:
        return self._checkpoint_manager.load(execution_id)

    def _prepare_approval_resume_state(
        self,
        execution_id: str,
        *,
        metadata_updates: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        saved = self._checkpoint_manager.load(execution_id)
        if saved is None:
            raise GraphExecutionError(
                f"No checkpoint to resume for execution_id={execution_id}",
                execution_id=execution_id,
            )

        state = dict(saved)
        metadata = dict(state.get("metadata") or {})
        if metadata_updates:
            metadata.update(metadata_updates)
        metadata["auto_approve"] = True
        metadata["resume_from_approval"] = True
        if state.get("decision"):
            metadata["executive_decision_seed"] = state["decision"]
        if state.get("understanding"):
            metadata["executive_understanding_seed"] = state["understanding"]

        state["execution_id"] = execution_id
        state["metadata"] = metadata
        state["status"] = "resuming"
        return state

    async def resume(
        self,
        execution_id: str,
        *,
        metadata_updates: dict[str, Any] | None = None,
    ) -> AgentState:
        """Continue a waiting_approval run without re-planning (same checkpoint)."""
        state = self._prepare_approval_resume_state(
            execution_id,
            metadata_updates=metadata_updates,
        )
        trace_id = str(state.get("trace_id") or uuid.uuid4().hex[:16])
        config = {"configurable": {"thread_id": f"{execution_id}:approved"}}

        logger.info(
            "graph resume started | execution_id=%s trace_id=%s status=resuming",
            execution_id,
            trace_id,
        )
        try:
            result = await self._graph.ainvoke(state, config)
            final_state = dict(_ensure_agent_state(result))
            final_state["execution_id"] = execution_id
            self._checkpoint_manager.save(execution_id, final_state)
            logger.info(
                "graph resume completed | execution_id=%s trace_id=%s status=%s",
                execution_id,
                trace_id,
                final_state.get("status", "unknown"),
            )
            return final_state
        except Exception as exc:
            logger.error(
                "graph resume failed | execution_id=%s trace_id=%s status=failed error=%s",
                execution_id,
                trace_id,
                exc,
            )
            raise GraphExecutionError(
                f"Workflow resume failed: {exc}",
                execution_id=execution_id,
                trace_id=trace_id,
            ) from exc

    async def stream_resume(
        self,
        execution_id: str,
        *,
        metadata_updates: dict[str, Any] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream continuation of a waiting_approval run from checkpoint."""
        state = self._prepare_approval_resume_state(
            execution_id,
            metadata_updates=metadata_updates,
        )
        trace_id = str(state.get("trace_id") or uuid.uuid4().hex[:16])
        config = {"configurable": {"thread_id": f"{execution_id}:approved"}}

        logger.info(
            "graph resume stream started | execution_id=%s trace_id=%s status=resuming",
            execution_id,
            trace_id,
        )
        yield {
            "__resume__": {
                "execution_id": execution_id,
                "trace_id": trace_id,
                "status": "resuming",
                "metadata": state.get("metadata"),
                "task_plan": state.get("task_plan"),
            }
        }
        try:
            async for event in self._graph.astream(state, config, stream_mode="updates"):
                yield event
        except Exception as exc:
            logger.error(
                "graph resume stream failed | execution_id=%s trace_id=%s status=failed error=%s",
                execution_id,
                trace_id,
                exc,
            )
            raise GraphExecutionError(
                f"Workflow resume stream failed: {exc}",
                execution_id=execution_id,
                trace_id=trace_id,
            ) from exc


def _ensure_agent_state(result: Any) -> AgentState:
    if isinstance(result, dict):
        return AgentState(**result)
    raise GraphExecutionError("Graph returned unexpected state type")
