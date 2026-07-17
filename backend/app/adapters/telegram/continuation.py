from __future__ import annotations

import logging
import re
from typing import Any
from uuid import UUID

from app.agent_runtime.state.models import AgentState
from app.brand_style.models import BrandProfile
from app.document_intelligence.ast.builder import build_document_ast
from app.document_intelligence.ast.models import ASTNode, DocumentAST
from app.document_renderer.models import OutputFormat, RenderRequest
from app.document_renderer.renderer import DocumentRendererService, RenderArtifactService
from app.quality.nodes.quality_gate_node import QualityGateNode
from app.revision.manager import RevisionManager
from app.revision.models import RevisionStatus
from app.revision.nodes.revision_node import RevisionNode
from app.revision.parsers.feedback_parser import build_revision_request_from_review
from app.services.artifact_service import ArtifactService
from app.skills.registry import CapabilityRegistry
from app.storage.storage_interface import StorageInterface

logger = logging.getLogger(__name__)


class TelegramGraphContinuation:
    """Resume existing graph nodes for Telegram revision without changing AgentRuntime."""

    def __init__(
        self,
        *,
        revision_node: RevisionNode | None = None,
        quality_gate_node: QualityGateNode | None = None,
        revision_manager: RevisionManager | None = None,
        capability_registry: CapabilityRegistry | None = None,
    ) -> None:
        self._revision_node = revision_node
        self._quality_gate_node = quality_gate_node
        self._revision_manager = revision_manager
        self._registry = capability_registry

    async def continue_revision(self, prior_state: dict[str, Any], user_feedback: str) -> dict[str, Any]:
        if self._revision_manager is None and self._registry is None:
            raise RuntimeError("Revision continuation is not configured")

        state: AgentState = dict(prior_state)
        metadata = dict(state.get("metadata") or {})
        metadata["user_feedback"] = user_feedback
        context = dict(state.get("context") or {})
        execution_context = dict(state.get("execution_context") or {})
        for key in ("client_id", "project_id", "client_name", "deliverable_kind"):
            if metadata.get(key) is None and context.get(key) is not None:
                metadata[key] = context.get(key)
            if execution_context.get(key) is None and metadata.get(key) is not None:
                execution_context[key] = metadata.get(key)
        state["metadata"] = metadata
        state["context"] = context
        state["execution_context"] = execution_context

        merged = await self._apply_user_revision(state, user_feedback)
        merged["status"] = "revised"
        return merged

    def _build_user_revision_request(
        self, state: dict[str, Any], user_feedback: str
    ) -> Any:
        source_artifact_id = (
            (state.get("revision_result") or {}).get("artifact_id")
            or (state.get("render_result") or {}).get("artifact_id")
        )
        return build_revision_request_from_review(
            issues=[],
            suggested_changes=[],
            source_artifact_id=source_artifact_id,
            user_feedback=user_feedback,
            revision_count=int(state.get("revision_count") or 0),
            metadata={"user_driven": True, "telegram": True},
        )

    async def _apply_user_revision(self, state: dict[str, Any], user_feedback: str) -> dict[str, Any]:
        context = state.get("execution_context") or state.get("context") or {}
        client_id = _to_uuid(
            (state.get("metadata") or {}).get("client_id")
            or context.get("client_id")
        )
        project_id = _to_uuid(
            (state.get("metadata") or {}).get("project_id")
            or context.get("project_id")
        )
        brand_profile = context.get("brand_profile") or (context.get("extensions") or {}).get(
            "agency_brand_profile"
        )
        source_artifact_id = (
            (state.get("revision_result") or {}).get("artifact_id")
            or (state.get("render_result") or {}).get("artifact_id")
        )

        if self._registry is not None:
            skill = self._registry.get_skill_for_capability("document_revision")
            if skill is not None:
                request = self._build_user_revision_request(state, user_feedback)
                payload = {
                    "user_feedback": user_feedback,
                    "revision_request": request.model_dump(mode="json"),
                    "document_ast": state.get("document_ast"),
                    "source_artifact_id": request.source_artifact_id,
                    "client_id": str(client_id) if client_id else None,
                    "project_id": str(project_id) if project_id else None,
                    "brand_profile": brand_profile,
                    "context": context,
                    "trace_id": state.get("trace_id", "-"),
                    "revision_count": int(state.get("revision_count") or 0),
                }
                skill_result = await skill.execute(payload)
                revision_result = skill_result.get("revision_result") or {}
                render_meta = (revision_result.get("metadata") or {}).get("render_result")
                update = {
                    **state,
                    "revision_result": revision_result,
                    "document_ast": revision_result.get("document_ast") or state.get("document_ast"),
                    "revision_count": int(
                        (revision_result.get("metadata") or {}).get("revision_count")
                        or int(state.get("revision_count") or 0) + 1
                    ),
                    "status": "revised",
                }
                if render_meta:
                    update["render_result"] = render_meta
                return update

        if self._revision_manager is None:
            return state

        request = self._build_user_revision_request(state, user_feedback)
        result = await self._revision_manager.apply_revision(
            request,
            document_ast=state.get("document_ast"),
            context=context,
            brand_profile=brand_profile,
            client_id=client_id,
            project_id=project_id,
            trace_id=state.get("trace_id", "-"),
            user_driven=True,
        )
        render_meta = (result.metadata or {}).get("render_result")
        update = {
            **state,
            "revision_result": result.model_dump(mode="json"),
            "document_ast": result.document_ast or state.get("document_ast"),
            "revision_count": int((result.metadata or {}).get("revision_count") or request.revision_count + 1),
            "status": "revised" if result.status == RevisionStatus.COMPLETED else state.get("status"),
        }
        if render_meta:
            update["render_result"] = render_meta
        return update


def _to_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None


class TelegramArtifactDelivery:
    """Send rendered artifacts to Telegram using existing ArtifactService + storage."""

    def __init__(
        self,
        artifact_service: ArtifactService | None,
        storage: StorageInterface | None,
    ) -> None:
        self._artifact_service = artifact_service
        self._storage = storage

    async def collect_artifacts(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        artifact_ids: list[str] = []
        for raw_id in state.get("artifact_ids") or []:
            if raw_id and str(raw_id) not in artifact_ids:
                artifact_ids.append(str(raw_id))
        for render in state.get("render_results") or []:
            if isinstance(render, dict):
                raw_id = render.get("artifact_id")
                if raw_id and str(raw_id) not in artifact_ids:
                    artifact_ids.append(str(raw_id))
        render = state.get("render_result") or {}
        revision = state.get("revision_result") or {}
        for raw_id in (revision.get("artifact_id"), render.get("artifact_id")):
            if raw_id and str(raw_id) not in artifact_ids:
                artifact_ids.append(str(raw_id))

        plan = state.get("task_plan") or {}
        for step in plan.get("steps") or []:
            if not isinstance(step, dict):
                continue
            if not _step_is_final_file(step):
                continue
            result = step.get("result") or {}
            step_render = result.get("render_result") or {}
            raw_id = step_render.get("artifact_id") if isinstance(step_render, dict) else None
            if raw_id and str(raw_id) not in artifact_ids:
                artifact_ids.append(str(raw_id))

        if self._artifact_service is None:
            return _artifact_stubs_from_state(state, artifact_ids)

        artifacts: list[dict[str, Any]] = []
        for raw_id in artifact_ids:
            try:
                artifact = await self._artifact_service.get_by_id(UUID(str(raw_id)))
            except (ValueError, TypeError):
                continue
            if artifact is None:
                continue
            artifacts.append(artifact.model_dump(mode="json"))
        return artifacts

    async def collect_deliverable_artifacts(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        """Return artifacts for Telegram delivery, materializing DOCX if render forgot to store."""
        artifacts = await self.collect_artifacts(state)
        already = {str(item.get("id")) for item in artifacts if item.get("id")}
        materialized = await self._materialize_plan_artifacts(state, already=set(already))
        by_id: dict[str, dict[str, Any]] = {
            str(item.get("id")): item for item in artifacts if item.get("id")
        }
        for item in materialized:
            aid = str(item.get("id") or item.get("artifact_id") or "")
            if aid:
                by_id[aid] = item
        artifacts = list(by_id.values())
        if artifacts:
            logger.info(
                "telegram deliverables ready | count=%d names=%s",
                len(artifacts),
                [item.get("name") for item in artifacts],
            )
            return artifacts
        fallback = await self._materialize_missing_artifact(state)
        if fallback:
            return fallback
        return await self._inline_render_artifact(state)

    async def _materialize_plan_artifacts(
        self,
        state: dict[str, Any],
        *,
        already: set[str],
    ) -> list[dict[str, Any]]:
        """Store one DOCX per completed plan step that still has no artifact_id.

        ``already`` is the set of artifact ids already loaded for delivery; this
        method must not rely on mutating it for the caller's merge logic — it
        only skips steps that already have a sendable artifact.
        """
        if self._artifact_service is None:
            return []
        client_id, project_id = _resolve_client_project(state)
        if client_id is None or project_id is None:
            logger.warning(
                "telegram plan-step materialize skipped | client_id=%s project_id=%s",
                client_id,
                project_id,
            )
            return []

        plan = state.get("task_plan") or {}
        steps = plan.get("steps") or []
        if not isinstance(steps, list) or not steps:
            return []

        brand_profile = _brand_profile_from_state(state)
        render_service = RenderArtifactService(
            DocumentRendererService(),
            artifact_service=self._artifact_service,
        )
        produced: list[dict[str, Any]] = []
        seen_local: set[str] = set(already)

        for step in steps:
            if not isinstance(step, dict):
                continue
            if not _step_is_final_file(step):
                continue
            result = step.get("result") or {}
            if not isinstance(result, dict):
                continue
            render = result.get("render_result") if isinstance(result.get("render_result"), dict) else {}
            existing_id = render.get("artifact_id")
            if existing_id and str(existing_id) in seen_local:
                continue
            if existing_id and str(existing_id) not in seen_local:
                try:
                    artifact = await self._artifact_service.get_by_id(UUID(str(existing_id)))
                except (ValueError, TypeError):
                    artifact = None
                if artifact is not None:
                    dumped = artifact.model_dump(mode="json")
                    produced.append(dumped)
                    seen_local.add(str(existing_id))
                    continue

            # Only rematerialize final file steps that already produced an AST/render.
            if not render and not result.get("document_ast"):
                creation = result.get("document_creation_result") or {}
                if not (isinstance(creation, dict) and creation.get("document_ast")):
                    continue

            ast_raw = result.get("document_ast")
            if not isinstance(ast_raw, dict):
                creation = result.get("document_creation_result") or {}
                if isinstance(creation, dict):
                    ast_raw = creation.get("document_ast")
            if not isinstance(ast_raw, dict):
                continue

            params = step.get("parameters") if isinstance(step.get("parameters"), dict) else {}
            title = _human_document_title(
                params=params,
                render=render,
                step=step,
                state=state,
            )
            try:
                request = RenderRequest(
                    document_structure=_coerce_document_ast(ast_raw),
                    brand_profile=brand_profile,
                    output_format=_output_format_from_state(state, render),
                    metadata={
                        **dict(render.get("metadata") or {}),
                        "title": title,
                        "deliverable_kind": params.get("deliverable_kind"),
                    },
                    client_id=client_id,
                    project_id=project_id,
                    name=f"{_safe_filename(str(title))}.docx",
                )
                stored = await render_service.render_and_store(request)
            except Exception as exc:
                logger.warning(
                    "telegram plan-step materialize failed | step=%s error=%s",
                    step.get("description"),
                    exc,
                )
                continue
            if stored.artifact_id is None:
                continue
            try:
                artifact = await self._artifact_service.get_by_id(stored.artifact_id)
            except Exception:
                artifact = None
            if artifact is None:
                continue
            dumped = artifact.model_dump(mode="json")
            produced.append(dumped)
            seen_local.add(str(stored.artifact_id))
            logger.info(
                "telegram plan-step artifact materialized | artifact_id=%s title=%s",
                stored.artifact_id,
                title,
            )
        return produced
    async def _materialize_missing_artifact(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        if self._artifact_service is None:
            return []
        client_id, project_id = _resolve_client_project(state)
        if client_id is None or project_id is None:
            return []

        ast_raw = state.get("document_ast") or (state.get("document_creation_result") or {}).get(
            "document_ast"
        )
        if not isinstance(ast_raw, dict):
            return []

        render = state.get("render_result") or {}
        output_format = _output_format_from_state(state, render)
        brand_profile = _brand_profile_from_state(state)
        title = (
            (render.get("metadata") or {}).get("title")
            or ((state.get("document_creation_result") or {}).get("metadata") or {}).get("title")
            or "document"
        )

        try:
            request = RenderRequest(
                document_structure=_coerce_document_ast(ast_raw),
                brand_profile=brand_profile,
                output_format=output_format,
                metadata=dict(render.get("metadata") or {}),
                client_id=client_id,
                project_id=project_id,
                name=f"{_safe_filename(title)}.{output_format.value}",
            )
            render_service = RenderArtifactService(
                DocumentRendererService(),
                artifact_service=self._artifact_service,
            )
            result = await render_service.render_and_store(request)
        except Exception as exc:
            logger.warning("telegram artifact materialize failed | error=%s", exc)
            return []

        if result.artifact_id is None:
            return []
        try:
            artifact = await self._artifact_service.get_by_id(result.artifact_id)
        except Exception:
            artifact = None
        if artifact is None:
            return []
        logger.info(
            "telegram artifact materialized on delivery | artifact_id=%s client_id=%s",
            artifact.id,
            client_id,
        )
        return [artifact.model_dump(mode="json")]

    async def _inline_render_artifact(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        """Last resort: render bytes in-process when DB store is unavailable."""
        ast_raw = state.get("document_ast") or (state.get("document_creation_result") or {}).get(
            "document_ast"
        )
        if not isinstance(ast_raw, dict):
            return []
        render = state.get("render_result") or {}
        if render and str(render.get("status") or "").upper() == "FAILED":
            return []
        try:
            request = RenderRequest(
                document_structure=_coerce_document_ast(ast_raw),
                brand_profile=_brand_profile_from_state(state),
                output_format=_output_format_from_state(state, render),
                metadata=dict(render.get("metadata") or {}),
                name="document.docx",
            )
            result = DocumentRendererService().render(request)
        except Exception as exc:
            logger.warning("telegram inline render failed | error=%s", exc)
            return []
        if not result.file_bytes:
            return []
        filename = (
            (render.get("metadata") or {}).get("title")
            or request.metadata.get("title")
            or "document"
        )
        return [
            {
                "id": None,
                "name": f"{_safe_filename(str(filename))}.{request.output_format.value}",
                "mime_type": result.mime_type,
                "_inline_bytes": result.file_bytes,
            }
        ]

    async def download(self, artifact: dict[str, Any]) -> bytes | None:
        inline = artifact.get("_inline_bytes")
        if isinstance(inline, (bytes, bytearray)):
            return bytes(inline)
        if self._storage is None:
            return None
        path = artifact.get("storage_path")
        if not path:
            return None
        return await self._storage.download(str(path))


def _artifact_stubs_from_state(state: dict[str, Any], artifact_ids: list[str]) -> list[dict[str, Any]]:
    """Build minimal deliverable metadata from graph state when ArtifactService is absent."""
    if not artifact_ids:
        return []
    render = state.get("render_result") or {}
    revision = state.get("revision_result") or {}
    by_id: dict[str, dict[str, Any]] = {}
    for item in state.get("render_results") or []:
        if isinstance(item, dict) and item.get("artifact_id"):
            by_id[str(item["artifact_id"])] = item
    if render.get("artifact_id"):
        by_id.setdefault(str(render["artifact_id"]), render)
    if revision.get("artifact_id"):
        by_id[str(revision["artifact_id"])] = revision

    stubs: list[dict[str, Any]] = []
    for raw_id in artifact_ids:
        source = by_id.get(str(raw_id), render)
        stubs.append(
            {
                "id": raw_id,
                "name": source.get("filename") or source.get("name") or "document.docx",
                "mime_type": source.get("mime_type")
                or "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "storage_path": source.get("storage_path"),
            }
        )
    return stubs


def _resolve_client_project(state: dict[str, Any]) -> tuple[UUID | None, UUID | None]:
    execution_context = state.get("execution_context") or state.get("context") or {}
    metadata = state.get("metadata") or {}
    client_raw = (
        metadata.get("business_client_id")
        or execution_context.get("business_client_id")
        or metadata.get("client_id")
        or execution_context.get("client_id")
    )
    project_raw = metadata.get("project_id") or execution_context.get("project_id")
    client_id = _to_uuid(client_raw)
    project_id = _to_uuid(project_raw)
    return client_id, project_id


def _output_format_from_state(state: dict[str, Any], render: dict[str, Any]) -> OutputFormat:
    raw = (
        render.get("mime_type")
        or (render.get("metadata") or {}).get("format")
        or (render.get("metadata") or {}).get("output_format")
        or ((state.get("document_creation_result") or {}).get("metadata") or {}).get("document_type")
        or "docx"
    )
    raw_s = str(raw).lower()
    if "presentation" in raw_s or raw_s.endswith("pptx"):
        return OutputFormat.PPTX
    if raw_s.endswith("pdf"):
        return OutputFormat.PDF
    return OutputFormat.DOCX


def _brand_profile_from_state(state: dict[str, Any]) -> BrandProfile | None:
    from app.brand_style.resolve import resolve_brand_profile

    execution_context = state.get("execution_context") or {}
    context = state.get("context") if isinstance(state.get("context"), dict) else {}
    merged = {**context, **execution_context} if isinstance(execution_context, dict) else context
    return resolve_brand_profile(payload=merged, context=merged)


_FINAL_FILE_CAPABILITIES = frozenset(
    {
        "document_generation",
        "document_rendering",
    }
)

_INSTRUCTION_TITLE = re.compile(
    r"^(research|create|fill|prepare|write|analyze|gather|collect|build|draft|"
    r"исследуй|создай|заполни|подготов|напиши|собери)\b",
    re.IGNORECASE,
)


def _step_is_final_file(step: dict[str, Any]) -> bool:
    return str(step.get("capability") or "") in _FINAL_FILE_CAPABILITIES


def _human_document_title(
    *,
    params: dict[str, Any],
    render: dict[str, Any],
    step: dict[str, Any],
    state: dict[str, Any],
) -> str:
    candidates = [
        params.get("document_title"),
        (render.get("metadata") or {}).get("title"),
        (render.get("name") or "").rsplit(".", 1)[0] if render.get("name") else None,
        (state.get("metadata") or {}).get("document_title"),
    ]
    for raw in candidates:
        title = str(raw or "").strip()
        if title and not _INSTRUCTION_TITLE.match(title) and len(title) <= 80:
            return title
    client = (
        (state.get("metadata") or {}).get("client_name")
        or (state.get("context") or {}).get("client_name")
        or ""
    )
    kind = params.get("deliverable_kind")
    if kind:
        from app.document_intelligence.deliverable import deliverable_file_title

        return deliverable_file_title(kind, str(client) if client else None)
    if client:
        return f"Документ {client}"
    return "Документ"


def _safe_filename(title: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._- " else "_" for ch in title.strip())
    return (cleaned[:80] or "document").strip()


def _coerce_document_ast(ast_raw: Any) -> DocumentAST:
    if isinstance(ast_raw, DocumentAST):
        return ast_raw
    if not isinstance(ast_raw, dict):
        raise TypeError("document_ast must be a dict or DocumentAST")
    if "root" in ast_raw:
        return DocumentAST.model_validate(ast_raw)
    return build_document_ast(ASTNode.model_validate(ast_raw))
