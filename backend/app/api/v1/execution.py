from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status

from app.adapters.telegram.media import MediaIngestor
from app.adapters.telegram.models import InboundMedia
from app.agent_runtime.checkpoint.manager import CheckpointManager
from app.agent_runtime.exceptions import GraphExecutionError
from app.agent_runtime.runtime import AgentRuntime
from app.api.deps import (
    get_checkpoint_manager,
    get_knowledge_manager,
    get_learning_manager,
    get_memory_manager,
)
from app.api.deps import get_business_client_resolver
from app.api.v1.dependencies import get_agent_runtime
from app.clients.resolver import BusinessClientResolver
from app.core.config import get_settings
from app.knowledge.manager import KnowledgeManager
from app.learning.manager import LearningManager
from app.llm.gateway import create_llm_gateway
from app.media.transcription import AudioTranscriber
from app.memory.manager import MemoryManager
from app.memory.persist_candidates import persist_memory_candidates
from app.revision.accept import persist_accepted_revision
from app.schemas.execution import (
    ExecutionAcceptRequest,
    ExecutionAcceptResponse,
    ExecutionRunRequest,
    ExecutionRunResponse,
)

router = APIRouter(prefix="/execution", tags=["execution"])


def _resolve_ids(state: dict, client_id: UUID | None, project_id: UUID | None) -> tuple[UUID | None, UUID | None]:
    resolved_client = client_id
    resolved_project = project_id
    metadata = state.get("metadata") or {}
    context = state.get("context") or state.get("execution_context") or {}
    for source in (metadata, context):
        if resolved_client is None and source.get("client_id"):
            try:
                resolved_client = UUID(str(source["client_id"]))
            except (ValueError, TypeError):
                pass
        if resolved_project is None and source.get("project_id"):
            try:
                resolved_project = UUID(str(source["project_id"]))
            except (ValueError, TypeError):
                pass
    return resolved_client, resolved_project


async def _enrich_run_context(
    *,
    user_input: str,
    context: dict,
    metadata: dict,
    client_id: UUID | None,
    project_id: UUID | None,
    business_client_resolver: BusinessClientResolver | None,
    trace_id: str | None,
) -> tuple[dict, dict]:
    enriched_context = dict(context)
    enriched_metadata = dict(metadata)
    if client_id is not None:
        enriched_context.setdefault("client_id", str(client_id))
        enriched_metadata.setdefault("client_id", str(client_id))
    if project_id is not None:
        enriched_context.setdefault("project_id", str(project_id))
        enriched_metadata.setdefault("project_id", str(project_id))

    needs_client = not enriched_context.get("client_id")
    needs_project = not enriched_context.get("project_id")
    if business_client_resolver is not None and (needs_client or needs_project):
        try:
            resolved = await business_client_resolver.resolve(
                user_input,
                trace_id=str(trace_id or "-"),
            )
        except Exception:
            resolved = None
        if resolved is not None:
            if needs_client:
                enriched_context["client_id"] = str(resolved.client_id)
                enriched_metadata.setdefault("client_id", str(resolved.client_id))
            if needs_project and resolved.project_id is not None:
                enriched_context["project_id"] = str(resolved.project_id)
                enriched_metadata.setdefault("project_id", str(resolved.project_id))
            if resolved.name:
                enriched_context.setdefault("client_name", resolved.name)
    return enriched_context, enriched_metadata


async def _persist_run_memory(
    *,
    memory_manager: MemoryManager,
    state: dict,
    client_id: UUID | None,
    project_id: UUID | None,
) -> int:
    resolved_client, resolved_project = _resolve_ids(state, client_id, project_id)
    saved = await persist_memory_candidates(
        memory_manager=memory_manager,
        state=state,
        client_id=resolved_client,
        project_id=resolved_project,
        session_id=(state.get("metadata") or {}).get("session_id"),
    )
    return len(saved)


@router.post("/run", response_model=ExecutionRunResponse)
async def run_execution(
    data: ExecutionRunRequest,
    request: Request,
    runtime: AgentRuntime = Depends(get_agent_runtime),
    memory_manager: MemoryManager = Depends(get_memory_manager),
    business_client_resolver: BusinessClientResolver = Depends(get_business_client_resolver),
) -> ExecutionRunResponse:
    trace_id = getattr(request.state, "trace_id", None)
    context, metadata = await _enrich_run_context(
        user_input=data.user_input,
        context=dict(data.context),
        metadata=dict(data.metadata),
        client_id=data.client_id,
        project_id=data.project_id,
        business_client_resolver=business_client_resolver,
        trace_id=trace_id,
    )

    try:
        state = await runtime.execute(
            data.user_input,
            trace_id=trace_id,
            context=context,
            metadata=metadata,
        )
    except GraphExecutionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    memory_count = await _persist_run_memory(
        memory_manager=memory_manager,
        state=state,
        client_id=data.client_id,
        project_id=data.project_id,
    )

    return ExecutionRunResponse(
        execution_id=str(state.get("execution_id", "")),
        trace_id=str(state.get("trace_id", trace_id or "")),
        status=str(state.get("status", "unknown")),
        result=state.get("result"),
        current_step=state.get("current_step"),
        decision=state.get("decision"),
        understanding=state.get("understanding"),
        memory_persisted_count=memory_count,
    )


@router.post("/run-media", response_model=ExecutionRunResponse)
async def run_execution_media(
    request: Request,
    user_input: str = Form(""),
    client_id: UUID | None = Form(None),
    project_id: UUID | None = Form(None),
    image: UploadFile | None = File(None),
    audio: UploadFile | None = File(None),
    document: UploadFile | None = File(None),
    runtime: AgentRuntime = Depends(get_agent_runtime),
    memory_manager: MemoryManager = Depends(get_memory_manager),
    business_client_resolver: BusinessClientResolver = Depends(get_business_client_resolver),
) -> ExecutionRunResponse:
    """Same product contract as /run, with optional image/audio/document uploads."""
    settings = get_settings()
    gateway = None
    try:
        gateway = create_llm_gateway(settings)
    except Exception:
        gateway = None

    ingestor = MediaIngestor(
        None,
        gateway=gateway,
        transcriber=AudioTranscriber(settings),
        settings=settings,
    )

    media: list[InboundMedia] = []
    payloads: dict[str, bytes] = {}

    if image is not None:
        data = await image.read()
        media.append(
            InboundMedia(
                kind="photo",
                file_id="upload-image",
                filename=image.filename or "image.jpg",
                mime_type=image.content_type or "image/jpeg",
            )
        )
        payloads["upload-image"] = data

    if audio is not None:
        data = await audio.read()
        media.append(
            InboundMedia(
                kind="audio",
                file_id="upload-audio",
                filename=audio.filename or "audio.ogg",
                mime_type=audio.content_type or "audio/ogg",
            )
        )
        payloads["upload-audio"] = data

    if document is not None:
        data = await document.read()
        media.append(
            InboundMedia(
                kind="document",
                file_id="upload-document",
                filename=document.filename or "document",
                mime_type=document.content_type,
            )
        )
        payloads["upload-document"] = data

    if not media and not user_input.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide user_input and/or at least one of image, audio, document",
        )

    goal = user_input.strip()
    if not goal and media:
        kind = media[0].kind
        if kind in {"voice", "audio", "video_note"}:
            goal = "Расшифруй и проанализируй это аудио."
        elif kind == "photo":
            goal = "Посмотри на это изображение и опиши, что на нём."
        else:
            goal = "Изучи этот документ и сделай краткое резюме."

    ingest = await ingestor.ingest(media, user_input=goal, payloads=payloads)
    context = dict(ingest.context)
    if ingest.notes:
        context["media_notes"] = ingest.notes
    trace_id = getattr(request.state, "trace_id", None)
    context, metadata = await _enrich_run_context(
        user_input=goal,
        context=context,
        metadata={"source": "api", "has_media": bool(media)},
        client_id=client_id,
        project_id=project_id,
        business_client_resolver=business_client_resolver,
        trace_id=trace_id,
    )

    if client_id is not None:
        context.setdefault("client_id", str(client_id))
    if project_id is not None:
        context.setdefault("project_id", str(project_id))

    metadata: dict = metadata
    try:
        state = await runtime.execute(
            goal,
            trace_id=trace_id,
            context=context,
            metadata=metadata,
        )
    except GraphExecutionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    memory_count = await _persist_run_memory(
        memory_manager=memory_manager,
        state=state,
        client_id=client_id,
        project_id=project_id,
    )

    return ExecutionRunResponse(
        execution_id=str(state.get("execution_id", "")),
        trace_id=str(state.get("trace_id", trace_id or "")),
        status=str(state.get("status", "unknown")),
        result=state.get("result"),
        current_step=state.get("current_step"),
        decision=state.get("decision"),
        understanding=state.get("understanding"),
        memory_persisted_count=memory_count,
    )


@router.post("/accept", response_model=ExecutionAcceptResponse)
async def accept_execution(
    data: ExecutionAcceptRequest,
    knowledge_manager: KnowledgeManager = Depends(get_knowledge_manager),
    memory_manager: MemoryManager = Depends(get_memory_manager),
    learning_manager: LearningManager = Depends(get_learning_manager),
    checkpoint_manager: CheckpointManager = Depends(get_checkpoint_manager),
) -> ExecutionAcceptResponse:
    """Persist accepted revision like Telegram Accept callback."""
    state = data.state
    if state is None and data.execution_id:
        state = checkpoint_manager.load(data.execution_id)
    if not state:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide state or a resolvable execution_id",
        )

    render = state.get("render_result") or {}
    revision = state.get("revision_result") or {}
    if not (render.get("artifact_id") or revision.get("artifact_id")):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No deliverable artifact to accept",
        )

    client_id, project_id = _resolve_ids(state, data.client_id, data.project_id)
    saved = await persist_accepted_revision(
        knowledge_manager=knowledge_manager,
        state=state,
        client_id=client_id,
        project_id=project_id,
        memory_manager=memory_manager,
        learning_manager=learning_manager,
    )
    memory_count = await _persist_run_memory(
        memory_manager=memory_manager,
        state=state,
        client_id=client_id,
        project_id=project_id,
    )
    return ExecutionAcceptResponse(
        accepted=True,
        knowledge_item_ids=[str(item.id) for item in saved],
        memory_persisted_count=memory_count,
    )
