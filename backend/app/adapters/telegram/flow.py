from typing import Any
import uuid

from app.agent_runtime.exceptions import GraphExecutionError
from app.agent_runtime.state.models import create_initial_state
from app.adapters.telegram.clarification import build_pending_clarification, merge_clarification_answer
from app.adapters.telegram.conversation_store import TelegramConversationState, TelegramFlowMode
from app.adapters.telegram.continuation import TelegramArtifactDelivery, TelegramGraphContinuation
from app.adapters.telegram.keyboard import approval_keyboard, retry_keyboard, revision_keyboard
from app.adapters.telegram.local_replies import maybe_local_reply
from app.adapters.telegram.mapper import VOICE_INPUT_PLACEHOLDER, TelegramMapper
from app.adapters.telegram.media import MediaIngestor
from app.adapters.telegram.models import TelegramCallbackRequest, TelegramExecutionRequest
from app.adapters.telegram.presenter import (
    extract_failure_reason,
    format_accept_message,
    format_approval_message,
    format_completion_message,
    format_delivery_summary,
    format_error_message,
    format_no_deliverable_message,
    format_revision_changes,
    format_revision_prompt,
    format_runtime_error_message,
)
from app.adapters.telegram.progress import TelegramProgressMessenger
from app.adapters.telegram.chat_responder import answer_simple_chat
from app.adapters.telegram.revision import (
    is_attachment_transform_request,
    is_contextual_revision_message,
    is_new_deliverable_task,
    is_new_task,
    is_product_feedback_message,
    is_simple_chat_message,
    should_revise_last_deliverable,
)
from app.adapters.telegram.sender import TelegramSender
from app.adapters.telegram.session import TelegramSessionManager
from app.adapters.telegram.status_copy import (
    VOICE_LISTENING,
    VOICE_TRANSCRIPTION_FAILED,
    format_llm_unavailable,
)
from app.agent_runtime.runtime import AgentRuntime
from app.agents.executive.agent import ExecutiveAgent, ExecutiveAgentError
from app.agents.intent.policy import extract_chat_reply, is_chat_decision, is_task_decision
from app.clients.resolver import BusinessClientResolver
from app.llm.exceptions import LLMError
from app.orchestration.orchestrator import Orchestrator


class TelegramProductFlow:
    """Telegram product UX over existing runtime, orchestrator, and revision nodes."""

    def __init__(
        self,
        *,
        runtime: AgentRuntime,
        session_manager: TelegramSessionManager,
        sender: TelegramSender,
        conversation_store,
        mapper: TelegramMapper | None = None,
        progress_messenger: TelegramProgressMessenger | None = None,
        continuation: TelegramGraphContinuation | None = None,
        artifact_delivery: TelegramArtifactDelivery | None = None,
        orchestrator: Orchestrator | None = None,
        executive_agent: ExecutiveAgent | None = None,
        business_client_resolver: BusinessClientResolver | None = None,
        knowledge_manager=None,
        memory_manager=None,
        learning_manager=None,
        media_ingestor: MediaIngestor | None = None,
    ) -> None:
        self._runtime = runtime
        self._sessions = session_manager
        self._sender = sender
        self._store = conversation_store
        self._mapper = mapper or TelegramMapper()
        self._progress = progress_messenger or TelegramProgressMessenger(sender)
        self._continuation = continuation
        self._artifacts = artifact_delivery or TelegramArtifactDelivery(None, None)
        self._orchestrator = orchestrator or Orchestrator()
        self._executive_agent = executive_agent
        self._business_client_resolver = business_client_resolver
        self._knowledge_manager = knowledge_manager
        self._memory_manager = memory_manager
        self._learning_manager = learning_manager
        self._media_ingestor = media_ingestor

    async def handle_message(self, request: TelegramExecutionRequest) -> dict[str, Any]:
        convo = self._store.get_or_create(request.telegram_user_id, request.telegram_chat_id)
        snapshot = await self._sessions.resolve(request.telegram_user_id)
        convo.workspace_id = snapshot.get("workspace_id")
        convo.session_id = snapshot.get("active_session_id")

        request = await self._ingest_media(request)

        if (
            request.user_input == VOICE_INPUT_PLACEHOLDER
            or bool((request.context or {}).get("voice_transcription_failed"))
        ):
            return await self._send_local_chat(request, convo, VOICE_TRANSCRIPTION_FAILED)

        # Cheap deterministic exits (no FSM ownership of the turn).
        from app.adapters.telegram.chat_intent import extract_weather_followup_city

        followup_city = extract_weather_followup_city(
            request.user_input,
            convo.last_user_input,
        )
        if followup_city is not None:
            local = await maybe_local_reply(f"какая сейчас погода в {followup_city}")
            if local is not None:
                return await self._send_local_chat(request, convo, local)

        local = await maybe_local_reply(request.user_input)
        if local is not None:
            return await self._send_local_chat(request, convo, local)

        if is_product_feedback_message(request.user_input):
            return await self._send_local_chat(
                request,
                convo,
                "Понял: на простые вопросы отвечаю текстом в чат, без файла.",
            )

        # New task / chat / attachments always leave revision FSM.
        if is_new_task(request.user_input) or bool(request.media):
            if convo.flow_mode in {
                TelegramFlowMode.REVISION_PROMPTED,
                TelegramFlowMode.COMPLETED,
                TelegramFlowMode.FAILED,
            }:
                convo.flow_mode = TelegramFlowMode.IDLE
                self._store.save(convo)

        if is_simple_chat_message(request.user_input):
            if convo.flow_mode == TelegramFlowMode.REVISION_PROMPTED:
                convo.flow_mode = TelegramFlowMode.COMPLETED
                self._store.save(convo)
            return await self._handle_simple_chat(request, convo, snapshot)

        if self._has_analysis_attachments(request):
            return await self._handle_attachment_analysis(request, convo, snapshot)

        # Photo/PDF + «сделай такой же / вордом» → document pipeline, not executive chat.
        if self._should_run_attachment_rewrite(request):
            return await self._run_execution(request, convo, snapshot)

        # Revision is opt-in only: explicit edit cues + live prior deliverable.
        if self._convo_has_deliverable(convo) and should_revise_last_deliverable(
            request.user_input,
            has_prior_deliverable=True,
            has_attachments=bool(request.media),
        ):
            return await self._handle_revision_feedback(
                request,
                convo,
                snapshot,
                contextual=convo.flow_mode != TelegramFlowMode.REVISION_PROMPTED,
            )

        if convo.flow_mode == TelegramFlowMode.REVISION_PROMPTED:
            # Prompted for edits, but message is not an edit → leave FSM to Executive.
            convo.flow_mode = TelegramFlowMode.COMPLETED
            self._store.save(convo)

        if convo.pending_clarification is not None:
            return await self._resume_pending_clarification(request, convo, snapshot)

        try:
            classification = await self._classify_intent(request, snapshot)
        except LLMError as exc:
            return await self._send_llm_unavailable(request, convo, exc)
        except ExecutiveAgentError as exc:
            text = "Не удалось понять запрос. Переформулируйте, пожалуйста."
            convo.flow_mode = TelegramFlowMode.FAILED
            self._store.save(convo)
            send_result = await self._sender.send_message(
                request.telegram_chat_id,
                text,
                reply_to_message_id=request.telegram_message_id,
            )
            return {
                "status": "failed",
                "intent": "classification_failed",
                "reply": text,
                "workspace_id": convo.workspace_id,
                "send_result": send_result,
                "error": str(exc),
            }

        if classification is not None:
            if is_chat_decision(classification.decision.action.value):
                return await self._handle_chat_response(request, convo, classification)
            if is_task_decision(classification.decision.action.value):
                return await self._run_execution(
                    request,
                    convo,
                    snapshot,
                    classification=classification,
                )

        return await self._run_execution(request, convo, snapshot)

    @staticmethod
    def _convo_has_deliverable(convo: TelegramConversationState) -> bool:
        state = convo.last_agent_state
        if not isinstance(state, dict):
            return False
        if state.get("document_ast"):
            return True
        if (state.get("render_result") or {}).get("artifact_id"):
            return True
        return False

    @staticmethod
    def _has_analysis_attachments(request: TelegramExecutionRequest) -> bool:
        if not request.media:
            return False
        # «переделай под Яндекс» + PDF → document pipeline, not chat summary
        if is_attachment_transform_request(request.user_input) or is_new_task(request.user_input):
            return False
        ctx = request.context or {}
        return bool(ctx.get("attached_documents") or ctx.get("attached_images"))

    @staticmethod
    def _should_run_attachment_rewrite(request: TelegramExecutionRequest) -> bool:
        ctx = request.context or {}
        has_source = bool(ctx.get("attached_documents") or ctx.get("attached_images"))
        if not has_source:
            return False
        return is_attachment_transform_request(request.user_input) or is_new_task(
            request.user_input
        )

    @staticmethod
    def _promote_images_to_documents(context: dict[str, Any]) -> None:
        """Treat vision descriptions as source documents for the rewrite pipeline."""
        docs = list(context.get("attached_documents") or [])
        if docs:
            return
        images = list(context.get("attached_images") or [])
        promoted: list[dict[str, Any]] = []
        for idx, image in enumerate(images, start=1):
            if not isinstance(image, dict):
                continue
            desc = (image.get("description") or "").strip()
            if len(desc) < 40:
                continue
            promoted.append(
                {
                    "title": image.get("filename") or f"Скрин документа {idx}.jpg",
                    "text": desc,
                    "mime_type": image.get("mime_type") or "image/jpeg",
                    "from_image": True,
                }
            )
        if promoted:
            context["attached_documents"] = promoted

    async def _handle_attachment_analysis(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        ctx = request.context or {}
        notes = list(ctx.get("media_notes") or [])
        docs = ctx.get("attached_documents") or []
        images = ctx.get("attached_images") or []
        if not docs and not images:
            text = "Вложение получено, но прочитать содержимое не удалось. Пришлите PDF/DOCX или скрин."
            if notes:
                text = "\n".join(notes) + "\n\n" + text
            return await self._send_local_chat(request, convo, text)

        gateway = getattr(self._executive_agent, "_gateway", None) if self._executive_agent else None
        if gateway is None:
            snippets: list[str] = []
            for doc in docs[:1]:
                body = (doc.get("text") or "").strip()
                if body:
                    snippets.append(body[:1200])
            for image in images[:1]:
                desc = (image.get("description") or "").strip()
                if desc:
                    snippets.append(desc[:1200])
            text = "\n\n".join(snippets) if snippets else "Вложение прочитано, но краткий разбор недоступен."
            if notes:
                text = "\n".join(notes) + "\n\n" + text
            return await self._send_local_chat(request, convo, text)

        try:
            reply = await answer_simple_chat(
                request.user_input
                or "Разбери присланный документ: структура, содержание, слабые места.",
                gateway,
                attachment_context=ctx,
            )
        except LLMError as exc:
            return await self._send_llm_unavailable(request, convo, exc)
        if notes:
            reply = "\n".join(notes) + "\n\n" + reply
        return await self._send_local_chat(request, convo, reply)

    async def _send_local_chat(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        text: str,
    ) -> dict[str, Any]:
        convo.flow_mode = TelegramFlowMode.COMPLETED
        convo.pending_clarification = None
        convo.last_user_input = request.user_input
        convo.last_execution_id = None
        convo.last_agent_state = None
        convo.artifact_ids = []
        self._store.save(convo)
        send_result = await self._sender.send_message(
            request.telegram_chat_id,
            text,
            reply_to_message_id=request.telegram_message_id,
        )
        return {
            "status": "completed",
            "intent": "chat",
            "reply": text,
            "local_reply": True,
            "workspace_id": convo.workspace_id,
            "send_result": send_result,
        }

    async def _send_llm_unavailable(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        exc: BaseException,
    ) -> dict[str, Any]:
        text = format_llm_unavailable(exc)
        convo.flow_mode = TelegramFlowMode.FAILED
        self._store.save(convo)
        send_result = await self._sender.send_message(
            request.telegram_chat_id,
            text,
            reply_to_message_id=request.telegram_message_id,
        )
        return {
            "status": "failed",
            "intent": "llm_unavailable",
            "reply": text,
            "workspace_id": convo.workspace_id,
            "send_result": send_result,
            "error": str(exc),
        }

    async def _classify_intent(
        self,
        request: TelegramExecutionRequest,
        snapshot: dict[str, Any],
    ):
        if self._executive_agent is None:
            return None
        context, metadata = self._build_runtime_payload(request, snapshot)
        state = create_initial_state(
            execution_id=uuid.uuid4().hex,
            trace_id=uuid.uuid4().hex[:16],
            user_input=request.user_input,
            context=context,
            metadata={**metadata, "intent_classification": True},
        )
        return await self._executive_agent.analyze(state)

    async def _handle_simple_chat(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        from app.adapters.telegram.chat_intent import (
            _LOOK_UP_FOLLOWUP,
            extract_weather_city,
            extract_weather_followup_city,
        )
        from app.adapters.telegram.local_replies import (
            fetch_live_chat_context,
            format_fx_fallback_reply,
            format_news_fallback_reply,
            is_fx_question,
            is_news_question,
            maybe_local_reply as _local,
        )

        followup_city = extract_weather_followup_city(
            request.user_input,
            convo.last_user_input,
        )
        if followup_city is not None:
            retry = await _local(f"какая сейчас погода в {followup_city}")
            if retry is not None:
                return await self._send_local_chat(request, convo, retry)

        # «а ты сам посмотри» after weather question → retry weather for prior city
        if _LOOK_UP_FOLLOWUP.search(request.user_input or "") and convo.last_user_input:
            city = extract_weather_city(convo.last_user_input)
            if city:
                retry = await _local(f"какая погода в {city}")
                if retry is not None:
                    return await self._send_local_chat(request, convo, retry)

        local = await maybe_local_reply(request.user_input)
        if local is not None:
            return await self._send_local_chat(request, convo, local)

        # Conversational Q&A goes to the chat LLM (ChatGPT-like), not executive templates.
        live_context = await fetch_live_chat_context(request.user_input)
        gateway = getattr(self._executive_agent, "_gateway", None) if self._executive_agent else None
        if gateway is not None:
            try:
                reply = await answer_simple_chat(
                    request.user_input,
                    gateway,
                    trace_id=str(request.metadata.get("trace_id") or "-"),
                    live_context=live_context,
                )
                return await self._send_local_chat(request, convo, reply)
            except LLMError:
                pass

        if is_fx_question(request.user_input):
            fallback = format_fx_fallback_reply(request.user_input, context=live_context)
            if fallback:
                return await self._send_local_chat(request, convo, fallback)

        if is_news_question(request.user_input):
            news_fallback = format_news_fallback_reply(context=live_context)
            if news_fallback:
                return await self._send_local_chat(request, convo, news_fallback)

        return await self._send_local_chat(
            request,
            convo,
            "Не смог ответить в чат. Переформулируйте или попросите файл явно: «сделай КП для …».",
        )

    async def _handle_chat_response(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        classification,
    ) -> dict[str, Any]:
        action = classification.decision.action.value
        if action == "ASK_CLARIFICATION":
            convo.flow_mode = TelegramFlowMode.PENDING_CLARIFICATION
            convo.pending_clarification = build_pending_clarification(
                user_input=request.user_input,
                classification=classification,
            )
            convo.last_user_input = request.user_input
            convo.last_execution_id = None
            convo.last_agent_state = None
            self._store.save(convo)

            text = extract_chat_reply(classification.decision.model_dump()) or (
                "Уточните, пожалуйста, детали задачи."
            )
            send_result = await self._sender.send_message(
                request.telegram_chat_id,
                text,
                reply_to_message_id=request.telegram_message_id,
            )
            return {
                "status": "clarification",
                "intent": "chat",
                "reply": text,
                "decision": classification.decision.model_dump(),
                "workspace_id": convo.workspace_id,
                "send_result": send_result,
            }

        convo.flow_mode = TelegramFlowMode.COMPLETED
        convo.pending_clarification = None
        convo.last_user_input = request.user_input
        convo.last_execution_id = None
        convo.last_agent_state = None
        self._store.save(convo)

        text = extract_chat_reply(classification.decision.model_dump()) or "Привет! Я NOVA — AI-сотрудник агентства."
        send_result = await self._sender.send_message(
            request.telegram_chat_id,
            text,
            reply_to_message_id=request.telegram_message_id,
        )
        return {
            "status": "completed",
            "intent": "chat",
            "reply": text,
            "decision": classification.decision.model_dump(),
            "workspace_id": convo.workspace_id,
            "send_result": send_result,
        }

    async def _resume_pending_clarification(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        pending = convo.pending_clarification
        if pending is None:
            return await self._run_execution(request, convo, snapshot)

        merged_input = merge_clarification_answer(pending, request.user_input)
        convo.pending_clarification = None
        convo.flow_mode = TelegramFlowMode.IDLE
        self._store.save(convo)

        merged_request = request.model_copy(update={"user_input": merged_input})
        result = await self._run_execution(merged_request, convo, snapshot)
        result["resumed_from_clarification"] = True
        result["merged_input"] = merged_input
        return result

    async def handle_callback(self, request: TelegramCallbackRequest) -> dict[str, Any]:
        convo = self._store.get_or_create(request.telegram_user_id, request.telegram_chat_id)
        snapshot = await self._sessions.resolve(request.telegram_user_id)

        if request.action == "approve":
            return await self._handle_approval_resume(convo, snapshot)
        if request.action == "cancel":
            return await self._handle_cancel(convo, request)
        if request.action == "revise":
            return await self._handle_revise_prompt(convo, request)
        if request.action == "accept":
            return await self._handle_accept_version(convo, request)
        if request.action == "retry":
            return await self._handle_retry(convo, snapshot, request)

        return {"status": "ignored", "action": request.action}

    async def _run_execution(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
        *,
        classification=None,
    ) -> dict[str, Any]:
        convo.last_agent_state = None
        convo.revision_prompted_at = None
        convo.artifact_ids = []
        context, metadata = self._build_runtime_payload(request, snapshot)
        context["revision_count"] = 0
        metadata["revision_count"] = 0
        if classification is not None:
            # One Executive pass: reuse Telegram classification inside the graph.
            metadata["executive_decision_seed"] = classification.decision.model_dump(mode="json")
            metadata["executive_understanding_seed"] = classification.understanding.model_dump(
                mode="json"
            )
        await self._attach_business_client(request, convo, context, metadata)
        convo.flow_mode = TelegramFlowMode.RUNNING
        convo.last_user_input = request.user_input
        self._store.save(convo)

        progress_message_id = await self._progress.start(
            request.telegram_chat_id,
            reply_to_message_id=request.telegram_message_id,
        )
        convo.progress_message_id = progress_message_id
        self._store.save(convo)

        try:
            state = await self._execute_with_progress(
                request.user_input,
                chat_id=request.telegram_chat_id,
                progress_message_id=progress_message_id,
                context=context,
                metadata=metadata,
            )
        except GraphExecutionError as exc:
            return await self._handle_execution_failure(
                request,
                convo,
                progress_message_id,
                exc,
            )
        except Exception as exc:
            return await self._handle_execution_failure(
                request,
                convo,
                progress_message_id,
                GraphExecutionError(str(exc)),
            )

        state_dict = dict(state) if not isinstance(state, dict) else state
        return await self._deliver_outcome(request, convo, state_dict, progress_message_id)

    async def _handle_execution_failure(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        progress_message_id: int | None,
        exc: GraphExecutionError,
    ) -> dict[str, Any]:
        convo.flow_mode = TelegramFlowMode.FAILED
        self._store.save(convo)
        await self._progress.dismiss(request.telegram_chat_id, progress_message_id)

        reason = _safe_error_reason(str(exc))
        text = format_runtime_error_message(
            trace_id=getattr(exc, "trace_id", None),
            execution_id=getattr(exc, "execution_id", None),
            reason=reason,
        )
        send_result = await self._sender.send_message(
            request.telegram_chat_id,
            text,
            reply_markup=retry_keyboard(),
        )
        return {
            "status": "failed",
            "error": "execution_failed",
            "trace_id": getattr(exc, "trace_id", None),
            "execution_id": getattr(exc, "execution_id", None),
            "send_result": send_result,
        }

    async def _execute_with_progress(
        self,
        user_input: str,
        *,
        chat_id: int,
        progress_message_id: int | None,
        context: dict[str, Any],
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        final_state: dict[str, Any] | None = None
        last_progress: dict[str, Any] | None = None

        async for event in self._runtime.stream(
            user_input,
            context=context,
            metadata=metadata,
        ):
            if not isinstance(event, dict):
                continue
            for update in event.values():
                if not isinstance(update, dict):
                    continue
                if update.get("telegram_progress"):
                    last_progress = update["telegram_progress"]
                    progress_message_id = await self._progress.maybe_update(
                        chat_id,
                        progress_message_id,
                        last_progress,
                    )
                final_state = self._merge_state(final_state, update)

        if final_state is not None:
            await self._progress.finalize(chat_id, progress_message_id, last_progress)
            return final_state

        state = await self._runtime.execute(
            user_input,
            context=context,
            metadata=metadata,
        )
        state_dict = dict(state) if not isinstance(state, dict) else state
        await self._progress.finalize(chat_id, progress_message_id, state_dict.get("telegram_progress"))
        return state_dict

    async def _deliver_outcome(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        state: dict[str, Any],
        progress_message_id: int | None,
    ) -> dict[str, Any]:
        convo.last_execution_id = state.get("execution_id")
        convo.last_agent_state = state
        status = str(state.get("status") or "")

        if status == "waiting_approval":
            execution_id = state.get("execution_id")
            if execution_id and hasattr(self._runtime, "save_checkpoint"):
                self._runtime.save_checkpoint(str(execution_id), state)
            convo.flow_mode = TelegramFlowMode.WAITING_APPROVAL
            self._store.save(convo)
            text = format_approval_message(state.get("task_plan"))
            send_result = await self._sender.send_message(
                request.telegram_chat_id,
                text,
                reply_markup=approval_keyboard(),
            )
            return {
                "execution_id": state.get("execution_id"),
                "status": status,
                "reply": text,
                "send_result": send_result,
            }

        if status in {"execution_failed", "failed"} or status.endswith("_failed"):
            convo.flow_mode = TelegramFlowMode.FAILED
            self._store.save(convo)
            reason = extract_failure_reason(state)
            text = format_error_message(reason)
            send_result = await self._sender.send_message(
                request.telegram_chat_id,
                text,
                reply_markup=retry_keyboard(),
            )
            return {
                "execution_id": state.get("execution_id"),
                "status": status,
                "reply": text,
                "send_result": send_result,
            }

        convo.flow_mode = TelegramFlowMode.COMPLETED
        artifacts = await self._artifacts.collect_deliverable_artifacts(state)
        convo.artifact_ids = [item.get("id") for item in artifacts if item.get("id")]
        self._store.save(convo)

        if not artifacts:
            convo.flow_mode = TelegramFlowMode.FAILED
            self._store.save(convo)
            text = format_no_deliverable_message(state)
            send_result = await self._sender.send_message(
                request.telegram_chat_id,
                text,
                reply_markup=retry_keyboard(),
            )
            return {
                "execution_id": state.get("execution_id"),
                "trace_id": state.get("trace_id"),
                "status": "failed",
                "intent": "no_deliverable",
                "reply": text,
                "workspace_id": convo.workspace_id,
                "send_result": send_result,
                "progress_message_id": progress_message_id,
            }

        await self._persist_success_memory(state)

        await self._send_artifact_files(request.telegram_chat_id, artifacts)

        summary = format_delivery_summary(artifacts, state)
        send_result = await self._sender.send_message(
            request.telegram_chat_id,
            summary,
            reply_markup=revision_keyboard(),
        )

        return {
            "execution_id": state.get("execution_id"),
            "trace_id": state.get("trace_id"),
            "status": status,
            "reply": summary,
            "workspace_id": convo.workspace_id,
            "send_result": send_result,
            "progress_message_id": progress_message_id,
        }

    async def _handle_approval_resume(
        self,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        if convo.flow_mode != TelegramFlowMode.WAITING_APPROVAL or not convo.last_user_input:
            text = "Сейчас нет плана, ожидающего подтверждения."
            send_result = await self._sender.send_message(convo.telegram_chat_id, text)
            return {"status": "noop", "reply": text, "send_result": send_result}

        execution_id = convo.last_execution_id
        if not execution_id:
            return await self._approval_checkpoint_lost(convo)

        checkpoint = None
        if hasattr(self._runtime, "load_checkpoint"):
            checkpoint = self._runtime.load_checkpoint(str(execution_id))
        if checkpoint is None and isinstance(convo.last_agent_state, dict):
            # Conversation store may already be durable (Redis) — restore checkpoint from it.
            checkpoint = dict(convo.last_agent_state)
            if hasattr(self._runtime, "save_checkpoint"):
                self._runtime.save_checkpoint(str(execution_id), checkpoint)

        can_resume = (
            checkpoint is not None
            and hasattr(self._runtime, "stream_resume")
            and hasattr(self._runtime, "load_checkpoint")
            and self._runtime.load_checkpoint(str(execution_id)) is not None
        )
        if can_resume:
            return await self._run_approval_checkpoint_resume(
                convo,
                snapshot,
                str(execution_id),
            )

        return await self._approval_checkpoint_lost(convo)

    async def _approval_checkpoint_lost(self, convo: TelegramConversationState) -> dict[str, Any]:
        text = (
            "Состояние задачи после перезапуска не найдено — продолжить с того же места нельзя. "
            "Нажмите «Повторить» или опишите задачу заново."
        )
        convo.flow_mode = TelegramFlowMode.FAILED
        self._store.save(convo)
        send_result = await self._sender.send_message(
            convo.telegram_chat_id,
            text,
            reply_markup=retry_keyboard(),
        )
        return {
            "status": "failed",
            "intent": "checkpoint_lost",
            "reply": text,
            "send_result": send_result,
        }

    async def _run_approval_checkpoint_resume(
        self,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
        execution_id: str,
    ) -> dict[str, Any]:
        _, metadata = self._build_runtime_payload(
            TelegramExecutionRequest(
                user_input=convo.last_user_input or "",
                telegram_user_id=convo.telegram_user_id,
                telegram_chat_id=convo.telegram_chat_id,
                metadata={"auto_approve": True, "source": "telegram"},
                context={"channel": "telegram"},
            ),
            snapshot,
        )
        convo.flow_mode = TelegramFlowMode.RUNNING
        self._store.save(convo)

        progress_message_id = await self._progress.start(convo.telegram_chat_id)
        convo.progress_message_id = progress_message_id
        self._store.save(convo)

        final_state: dict[str, Any] | None = None
        last_progress: dict[str, Any] | None = None
        try:
            async for event in self._runtime.stream_resume(
                execution_id,
                metadata_updates={**metadata, "auto_approve": True},
            ):
                if not isinstance(event, dict):
                    continue
                for update in event.values():
                    if not isinstance(update, dict):
                        continue
                    if update.get("telegram_progress"):
                        last_progress = update["telegram_progress"]
                        progress_message_id = await self._progress.maybe_update(
                            convo.telegram_chat_id,
                            progress_message_id,
                            last_progress,
                        )
                    final_state = self._merge_state(final_state, update)

            if final_state is None:
                raise GraphExecutionError(
                    "Resume produced no state",
                    execution_id=execution_id,
                )

            final_state["execution_id"] = execution_id
            if hasattr(self._runtime, "save_checkpoint"):
                self._runtime.save_checkpoint(execution_id, final_state)
            await self._progress.finalize(
                convo.telegram_chat_id,
                progress_message_id,
                last_progress or final_state.get("telegram_progress"),
            )
            request = TelegramExecutionRequest(
                user_input=convo.last_user_input or "",
                telegram_user_id=convo.telegram_user_id,
                telegram_chat_id=convo.telegram_chat_id,
            )
            result = await self._deliver_outcome(request, convo, final_state, progress_message_id)
            result["resumed_from_checkpoint"] = True
            return result
        except GraphExecutionError as exc:
            return await self._handle_execution_failure(
                TelegramExecutionRequest(
                    user_input=convo.last_user_input or "",
                    telegram_user_id=convo.telegram_user_id,
                    telegram_chat_id=convo.telegram_chat_id,
                ),
                convo,
                progress_message_id,
                exc,
            )

    async def _handle_cancel(
        self,
        convo: TelegramConversationState,
        request: TelegramCallbackRequest,
    ) -> dict[str, Any]:
        if convo.last_execution_id:
            self._orchestrator.cancel_execution(convo.last_execution_id)
        convo.flow_mode = TelegramFlowMode.CANCELLED
        self._store.save(convo)
        text = "Выполнение отменено."
        send_result = await self._sender.send_message(convo.telegram_chat_id, text)
        return {"status": "cancelled", "reply": text, "send_result": send_result}

    async def _handle_revise_prompt(
        self,
        convo: TelegramConversationState,
        request: TelegramCallbackRequest,
    ) -> dict[str, Any]:
        from datetime import datetime

        convo.flow_mode = TelegramFlowMode.REVISION_PROMPTED
        convo.revision_prompted_at = datetime.now()
        self._store.save(convo)
        text = format_revision_prompt()
        send_result = await self._sender.send_message(convo.telegram_chat_id, text)
        return {"status": "revision_prompted", "reply": text, "send_result": send_result}

    async def _handle_revision_feedback(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
        *,
        contextual: bool = False,
    ) -> dict[str, Any]:
        if not convo.last_agent_state or self._continuation is None:
            text = "Сначала нужно получить результат, прежде чем вносить правки."
            send_result = await self._sender.send_message(request.telegram_chat_id, text)
            return {"status": "revision_unavailable", "reply": text, "send_result": send_result}

        try:
            state = await self._continuation.continue_revision(
                convo.last_agent_state,
                request.user_input,
            )
        except Exception as exc:
            text = format_error_message(str(exc))
            send_result = await self._sender.send_message(
                request.telegram_chat_id,
                text,
                reply_markup=retry_keyboard(),
            )
            return {"status": "revision_failed", "reply": text, "send_result": send_result}

        convo.last_agent_state = state
        convo.flow_mode = TelegramFlowMode.COMPLETED
        convo.revision_prompted_at = None
        self._store.save(convo)

        artifacts = await self._artifacts.collect_deliverable_artifacts(state)
        if not artifacts:
            convo.flow_mode = TelegramFlowMode.FAILED
            self._store.save(convo)
            text = format_no_deliverable_message(state)
            send_result = await self._sender.send_message(
                request.telegram_chat_id,
                text,
                reply_markup=retry_keyboard(),
            )
            return {
                "status": "revision_failed",
                "intent": "no_deliverable",
                "contextual": contextual,
                "reply": text,
                "send_result": send_result,
            }

        await self._send_artifact_files(request.telegram_chat_id, artifacts)
        reply = format_delivery_summary(artifacts, state)

        send_result = await self._sender.send_message(
            request.telegram_chat_id,
            reply,
            reply_markup=revision_keyboard(),
        )
        return {
            "status": "revised",
            "contextual": contextual,
            "reply": reply,
            "send_result": send_result,
        }

    async def _handle_accept_version(
        self,
        convo: TelegramConversationState,
        request: TelegramCallbackRequest,
    ) -> dict[str, Any]:
        from uuid import UUID

        from app.revision.accept import persist_accepted_revision

        if not convo.artifact_ids:
            text = (
                "Принимать нечего — файл документа не был создан. "
                "Уточните задачу или нажмите «Повторить»."
            )
            send_result = await self._sender.send_message(
                convo.telegram_chat_id,
                text,
                reply_markup=retry_keyboard(),
            )
            return {"status": "noop", "intent": "no_deliverable", "reply": text, "send_result": send_result}

        state = dict(convo.last_agent_state or {})
        client_id = None
        project_id = None
        try:
            raw_client = (state.get("metadata") or {}).get("client_id") or (
                state.get("context") or {}
            ).get("client_id")
            raw_project = (state.get("metadata") or {}).get("project_id") or (
                state.get("context") or {}
            ).get("project_id")
            if raw_client:
                client_id = UUID(str(raw_client))
            if raw_project:
                project_id = UUID(str(raw_project))
        except (ValueError, TypeError):
            pass

        saved = await persist_accepted_revision(
            knowledge_manager=self._knowledge_manager,
            state=state,
            client_id=client_id,
            project_id=project_id,
            memory_manager=self._memory_manager,
            learning_manager=self._learning_manager,
        )
        convo.flow_mode = TelegramFlowMode.COMPLETED
        if convo.last_agent_state is not None:
            convo.last_agent_state = {
                **convo.last_agent_state,
                "version_accepted": True,
                "accepted_knowledge_ids": [str(item.id) for item in saved],
            }
        self._store.save(convo)

        text = format_accept_message()
        send_result = await self._sender.send_message(convo.telegram_chat_id, text)
        return {
            "status": "accepted",
            "reply": text,
            "send_result": send_result,
            "knowledge_saved": len(saved),
        }

    async def _handle_retry(
        self,
        convo: TelegramConversationState,
        snapshot: dict[str, Any],
        request: TelegramCallbackRequest,
    ) -> dict[str, Any]:
        if not convo.last_user_input:
            text = "Нечего повторить. Опишите задачу текстом."
            send_result = await self._sender.send_message(convo.telegram_chat_id, text)
            return {"status": "noop", "reply": text, "send_result": send_result}

        exec_request = TelegramExecutionRequest(
            user_input=convo.last_user_input,
            telegram_user_id=convo.telegram_user_id,
            telegram_chat_id=convo.telegram_chat_id,
            metadata={"source": "telegram", "telegram_retry": True},
            context={"channel": "telegram"},
        )
        return await self._run_execution(exec_request, convo, snapshot)

    async def _send_artifact_files(self, chat_id: int, artifacts: list[dict[str, Any]]) -> None:
        for artifact in artifacts:
            data = await self._artifacts.download(artifact)
            if not data:
                continue
            await self._sender.send_document(
                chat_id,
                filename=str(artifact.get("name") or "artifact.bin"),
                file_data=data,
                mime_type=artifact.get("mime_type"),
            )

    async def _attach_business_client(
        self,
        request: TelegramExecutionRequest,
        convo: TelegramConversationState,
        context: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Find-or-create the business client this task is for and route the run to it.

        The run context's ``client_id``/``project_id`` are pointed at the real
        business client so artifacts land under it and client intelligence runs
        against it. The workspace/session binding stays on the transport identity
        (kept in metadata), so this is additive and safe when no client is named.
        """
        from app.adapters.telegram.chat_intent import is_attachment_transform_request
        from app.document_intelligence.deliverable import (
            COMMERCIAL_PROPOSAL,
            adapted_document_title,
            infer_deliverable_kind_for_task,
            infer_deliverable_kinds,
            source_document_title,
        )

        attached_docs = list((request.context or {}).get("attached_documents") or [])
        attached_images = list((request.context or {}).get("attached_images") or [])
        if (
            not attached_docs
            and attached_images
            and is_attachment_transform_request(request.user_input)
        ):
            self._promote_images_to_documents(request.context)
            attached_docs = list((request.context or {}).get("attached_documents") or [])
            if attached_docs:
                context["attached_documents"] = attached_docs

        attachment_rewrite = (
            bool(attached_docs) or bool(attached_images)
        ) and is_attachment_transform_request(request.user_input)
        deliverable_kinds = (
            []
            if attachment_rewrite
            else infer_deliverable_kinds(request.user_input)
        )
        deliverable_kind = infer_deliverable_kind_for_task(
            request.user_input,
            attached_documents=attached_docs,
            attachment_rewrite=attachment_rewrite,
        )
        if deliverable_kinds and not attachment_rewrite:
            # Keep primary kind aligned with first requested deliverable.
            deliverable_kind = deliverable_kinds[0]
        context["deliverable_kind"] = deliverable_kind
        request.metadata["deliverable_kind"] = deliverable_kind
        if deliverable_kinds:
            context["deliverable_kinds"] = deliverable_kinds
            request.metadata["deliverable_kinds"] = deliverable_kinds
        if attachment_rewrite:
            context["attachment_rewrite"] = True
            request.metadata["attachment_rewrite"] = True
            source_brand = (request.context or {}).get("source_brand_profile") or (
                attached_docs[0].get("brand_profile")
                if attached_docs and isinstance(attached_docs[0], dict)
                else None
            )
            if source_brand is not None:
                context["source_brand_profile"] = source_brand
                context["brand_profile"] = source_brand
                if metadata is not None:
                    metadata["source_brand_profile"] = True
        if metadata is not None:
            metadata["deliverable_kind"] = deliverable_kind
            if deliverable_kinds:
                metadata["deliverable_kinds"] = deliverable_kinds
            if attachment_rewrite:
                metadata["attachment_rewrite"] = True

        if self._business_client_resolver is None:
            if attachment_rewrite:
                source_title = source_document_title(attached_docs)
                title = adapted_document_title(
                    source_title=source_title,
                    client_name=None,
                    deliverable_kind=deliverable_kind,
                    user_input=request.user_input,
                )
                if title:
                    request.metadata.setdefault("document_title", title)
                    if metadata is not None:
                        metadata.setdefault("document_title", title)
            return

        try:
            resolved = await self._business_client_resolver.resolve(
                request.user_input,
                trace_id=str(request.metadata.get("trace_id") or "-"),
            )
        except Exception:  # resolution must never break task execution
            return
        if resolved is None:
            return

        context["client_id"] = str(resolved.client_id)
        context["business_client_id"] = str(resolved.client_id)
        context["client_name"] = resolved.name
        request.metadata["business_client_id"] = str(resolved.client_id)
        request.metadata["client_name"] = resolved.name
        source_title = source_document_title(attached_docs) if attachment_rewrite else None
        title = adapted_document_title(
            source_title=source_title,
            client_name=resolved.name,
            deliverable_kind=deliverable_kind,
            user_input=request.user_input,
        )
        if title:
            request.metadata.setdefault("document_title", title)
        elif deliverable_kind == COMMERCIAL_PROPOSAL:
            request.metadata.setdefault("document_title", f"КП {resolved.name}")
        if metadata is not None:
            metadata["business_client_id"] = str(resolved.client_id)
            metadata["client_name"] = resolved.name
            if title:
                metadata.setdefault("document_title", title)
            elif deliverable_kind == COMMERCIAL_PROPOSAL:
                metadata.setdefault("document_title", f"КП {resolved.name}")
        if resolved.project_id is not None:
            context["project_id"] = str(resolved.project_id)
            request.metadata["project_id"] = str(resolved.project_id)
            if metadata is not None:
                metadata["project_id"] = str(resolved.project_id)
        convo.business_client_id = str(resolved.client_id)
        convo.business_client_name = resolved.name

    async def _persist_success_memory(self, state: dict[str, Any]) -> None:
        if self._memory_manager is None:
            return
        from uuid import UUID

        from app.memory.persist_candidates import persist_memory_candidates

        client_id = None
        project_id = None
        try:
            raw_client = (state.get("metadata") or {}).get("client_id") or (
                state.get("context") or {}
            ).get("client_id")
            raw_project = (state.get("metadata") or {}).get("project_id") or (
                state.get("context") or {}
            ).get("project_id")
            if raw_client:
                client_id = UUID(str(raw_client))
            if raw_project:
                project_id = UUID(str(raw_project))
        except (ValueError, TypeError):
            pass
        await persist_memory_candidates(
            memory_manager=self._memory_manager,
            state=state,
            client_id=client_id,
            project_id=project_id,
        )

    async def _ingest_media(self, request: TelegramExecutionRequest) -> TelegramExecutionRequest:
        if not request.media or self._media_ingestor is None:
            return request

        audio_kinds = {"voice", "audio", "video_note"}
        awaiting_voice = request.user_input == VOICE_INPUT_PLACEHOLDER and any(
            item.kind in audio_kinds for item in request.media
        )
        if awaiting_voice:
            try:
                await self._sender.send_message(
                    request.telegram_chat_id,
                    VOICE_LISTENING,
                    reply_to_message_id=request.telegram_message_id,
                )
            except Exception:  # noqa: BLE001 - ack must not block transcription
                pass

        result = await self._media_ingestor.ingest(request.media, user_input=request.user_input)
        if not result.context and not result.notes and not awaiting_voice:
            return request

        context = {**request.context, **result.context}
        if result.notes:
            context["media_notes"] = result.notes

        updates: dict[str, Any] = {"context": context}
        transcripts = result.context.get("attached_transcripts") or []
        primary = ""
        if transcripts:
            primary = str(transcripts[0].get("transcript") or "").strip()

        if primary and (
            request.user_input == VOICE_INPUT_PLACEHOLDER or not (request.user_input or "").strip()
        ):
            updates["user_input"] = primary
        elif awaiting_voice and not primary:
            context["voice_transcription_failed"] = True
            updates["context"] = context

        return request.model_copy(update=updates)

    def _build_runtime_payload(
        self,
        request: TelegramExecutionRequest,
        snapshot: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        context = {
            **request.context,
            "client_id": snapshot["client_id"],
            "workspace_id": snapshot["workspace_id"],
            "project_id": snapshot.get("active_project_id"),
            "channel": "telegram",
        }
        metadata = {
            **request.metadata,
            "client_id": snapshot["client_id"],
            "workspace_id": snapshot["workspace_id"],
            "session_id": snapshot.get("active_session_id"),
            "source": "telegram",
        }
        if snapshot.get("active_artifact_id"):
            metadata["active_artifact_id"] = snapshot["active_artifact_id"]
        return context, metadata

    @staticmethod
    def _merge_state(current: dict[str, Any] | None, update: dict[str, Any]) -> dict[str, Any]:
        if current is None:
            return dict(update)
        merged = dict(current)
        merged.update(update)
        return merged


def _safe_error_reason(message: str) -> str | None:
    if not message:
        return None
    lowered = message.lower()
    if "traceback" in lowered:
        return None
    if message.startswith("Workflow "):
        _, _, tail = message.partition(": ")
        return tail or message
    return message
