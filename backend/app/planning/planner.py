import logging

from app.agents.executive.models import AgentUnderstanding
from app.agents.parsers.response_parser import ResponseParseError
from app.context.models import ExecutionContext
from app.llm.gateway import LLMGateway
from app.llm.models import LLMMessage
from app.planning.interfaces.planner import TaskPlannerInterface
from app.planning.models import PlanStatus, PlanStep, TaskPlan
from app.planning.parsers.plan_parser import parse_task_plan
from app.planning.prompt import PLANNER_SYSTEM_PROMPT, build_planner_user_message
from app.skills.models import Capability

logger = logging.getLogger(__name__)


class TaskPlannerError(Exception):
    """Raised when task planning fails."""


class TaskPlanner(TaskPlannerInterface):
    DEFAULT_MAX_RETRIES = 3

    def __init__(self, llm_gateway: LLMGateway, max_retries: int = DEFAULT_MAX_RETRIES) -> None:
        self._gateway = llm_gateway
        self._max_retries = max_retries

    async def create_plan(
        self,
        *,
        understanding: AgentUnderstanding,
        execution_context: ExecutionContext | dict,
        available_capabilities: list[Capability],
        trace_id: str = "-",
    ) -> TaskPlan:
        context_dict = (
            execution_context.model_dump()
            if isinstance(execution_context, ExecutionContext)
            else execution_context
        )
        forced = _maybe_attachment_rewrite_plan(
            understanding=understanding,
            context=context_dict,
            available_capabilities=available_capabilities,
        )
        if forced is None:
            forced = _maybe_multi_deliverable_plan(
                understanding=understanding,
                context=context_dict,
                available_capabilities=available_capabilities,
            )
        if forced is not None:
            logger.info(
                "task plan created | trace_id=%s steps=%d attempt=forced",
                trace_id,
                len(forced.steps),
            )
            return forced

        capability_prompt = [
            {"name": capability.name, "description": capability.description}
            for capability in available_capabilities
        ]

        messages: list[LLMMessage] = [
            LLMMessage(role="system", content=PLANNER_SYSTEM_PROMPT),
            LLMMessage(
                role="user",
                content=build_planner_user_message(
                    understanding.model_dump(),
                    context_dict,
                    capability_prompt,
                ),
            ),
        ]

        last_error: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                response = await self._gateway.complete(messages, temperature=0.3)
                plan = parse_task_plan(response.content)
                plan.status = PlanStatus.READY
                logger.info(
                    "task plan created | trace_id=%s steps=%d attempt=%d",
                    trace_id,
                    len(plan.steps),
                    attempt,
                )
                return plan
            except ResponseParseError as exc:
                last_error = exc
                logger.warning(
                    "task plan parse failed | trace_id=%s attempt=%d error=%s",
                    trace_id,
                    attempt,
                    exc,
                )
                messages.append(
                    LLMMessage(
                        role="user",
                        content="Return ONLY valid JSON matching the required plan schema.",
                    )
                )

        raise TaskPlannerError(
            f"Failed to create valid task plan after {self._max_retries} attempts: {last_error}"
        )


def _has_attached_source(context: dict) -> bool:
    if context.get("attached_documents") or context.get("attached_images"):
        return True
    extensions = context.get("extensions") if isinstance(context.get("extensions"), dict) else {}
    return bool(extensions.get("attached_documents") or extensions.get("attached_images"))


def _maybe_attachment_rewrite_plan(
    *,
    understanding: AgentUnderstanding,
    context: dict,
    available_capabilities: list[Capability],
) -> TaskPlan | None:
    """Deterministic plan when user attached a source file to adapt/rewrite."""
    if not _has_attached_source(context):
        return None
    names = {cap.name for cap in available_capabilities}
    goal = understanding.goal or context.get("user_input") or "Adapt attached document"
    if "document_generation" in names:
        steps = [
            PlanStep(
                description=(
                    "Воссоздать документ по присланному файлу/скрину: сохранить структуру "
                    "и содержание источника, собрать DOCX"
                ),
                capability="document_generation",
                dependencies=[],
            )
        ]
    elif {"document_creation", "document_writing", "document_rendering"} <= names:
        create = PlanStep(
            description="Собрать структуру документа из вложения и запроса",
            capability="document_creation",
            dependencies=[],
        )
        write = PlanStep(
            description="Написать текст документа",
            capability="document_writing",
            dependencies=[],
        )
        render = PlanStep(
            description="Собрать файл документа",
            capability="document_rendering",
            dependencies=[],
        )
        # Wire deps after IDs exist
        write.dependencies = [create.id]
        render.dependencies = [write.id]
        steps = [create, write, render]
    else:
        return None

    caps = [s.capability for s in steps]
    return TaskPlan(
        goal=str(goal),
        summary="Адаптация присланного документа",
        required_capabilities=caps,
        steps=steps,
        status=PlanStatus.READY,
    )


def _maybe_multi_deliverable_plan(
    *,
    understanding: AgentUnderstanding,
    context: dict,
    available_capabilities: list[Capability],
) -> TaskPlan | None:
    """One independent document_generation step per requested deliverable kind."""
    from app.document_intelligence.deliverable import (
        deliverable_file_title,
        deliverable_label,
        infer_deliverable_kinds,
        scoped_deliverable_goal,
    )

    if _has_attached_source(context):
        return None

    user_text = str(
        understanding.goal
        or context.get("user_input")
        or context.get("user_goal")
        or ""
    )
    kinds = list(context.get("deliverable_kinds") or [])
    if not kinds:
        kinds = infer_deliverable_kinds(user_text)
    if len(kinds) < 2:
        return None

    names = {cap.name for cap in available_capabilities}
    if "document_generation" not in names:
        return None

    client_name = context.get("client_name")
    if not isinstance(client_name, str) or not client_name.strip():
        from app.document_intelligence.deliverable import _client_from_goal

        client_name = _client_from_goal(user_text)
    client_name = client_name.strip() if isinstance(client_name, str) else None

    steps: list[PlanStep] = []
    for kind in kinds:
        title = deliverable_file_title(kind, client_name)
        scoped = scoped_deliverable_goal(
            kind,
            client_name=client_name,
            user_input=user_text,
        )
        steps.append(
            PlanStep(
                description=f"Подготовить {deliverable_label(kind)}"
                + (f" для {client_name}" if client_name else ""),
                capability="document_generation",
                dependencies=[],
                parameters={
                    "deliverable_kind": kind,
                    "document_title": title,
                    "user_goal": scoped,
                    "name": f"{title}.docx",
                },
            )
        )

    labels = ", ".join(deliverable_label(k) for k in kinds)
    return TaskPlan(
        goal=user_text or f"Подготовить: {labels}",
        summary=f"Несколько документов: {labels}",
        required_capabilities=["document_generation"],
        steps=steps,
        status=PlanStatus.READY,
    )
