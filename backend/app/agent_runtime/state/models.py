from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    """Base state schema for LangGraph workflow execution."""

    execution_id: str
    trace_id: str
    user_input: str
    messages: list[dict[str, Any]]
    context: dict[str, Any]
    execution_context: dict[str, Any]
    metadata: dict[str, Any]
    current_step: str | None
    understanding: dict[str, Any]
    decision: dict[str, Any]
    required_capabilities: dict[str, Any]
    task_plan: dict[str, Any] | None
    task_execution: dict[str, Any] | None
    execution_graph: dict[str, Any] | None
    execution_state: dict[str, Any] | None
    progress: float | None
    active_nodes: list[str] | None
    completed_nodes: list[str] | None
    failed_nodes: list[str] | None
    telegram_progress: dict[str, Any] | None
    document_creation_result: dict[str, Any] | None
    document_ast: dict[str, Any] | None
    review_result: dict[str, Any] | None
    revision_request: dict[str, Any] | None
    revision_result: dict[str, Any] | None
    revision_count: int
    knowledge_migration_result: dict[str, Any] | None
    workspace_context: dict[str, Any] | None
    background_task: dict[str, Any] | None
    observability_trace: dict[str, Any] | None
    presentation_plan: dict[str, Any] | None
    strategy_result: dict[str, Any] | None
    client_intelligence_result: dict[str, Any] | None
    analytics_result: dict[str, Any] | None
    research_result: dict[str, Any] | None
    learning_result: dict[str, Any] | None
    quality_check: dict[str, Any] | None

    render_result: dict[str, Any] | None
    render_results: list[dict[str, Any]] | None
    artifact_ids: list[str] | None
    result: dict[str, Any] | None
    status: str


def create_initial_state(
    *,
    execution_id: str,
    trace_id: str,
    user_input: str,
    context: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> AgentState:
    return AgentState(
        execution_id=execution_id,
        trace_id=trace_id,
        user_input=user_input,
        messages=[],
        context=context or {},
        metadata=metadata or {},
        current_step=None,
        revision_count=0,
        result=None,
        status="pending",
    )
