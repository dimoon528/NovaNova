import logging

from app.agents.parsers.response_parser import ResponseParseError
from app.document_writing.models import ContentWriteRequest, ContentWriteResult
from app.document_writing.parsers.writer_parser import parse_writer_response
from app.document_writing.placeholders import ast_to_dict, count_placeholders, has_placeholders
from app.document_writing.prompt import CONTENT_WRITER_SYSTEM_PROMPT, build_writer_user_message
from app.llm.gateway import LLMGateway
from app.llm.models import LLMMessage

logger = logging.getLogger(__name__)


class ContentWriterError(Exception):
    """Raised when content writing fails."""


class ContentWriter:
    DEFAULT_MAX_RETRIES = 3

    def __init__(self, llm_gateway: LLMGateway, max_retries: int = DEFAULT_MAX_RETRIES) -> None:
        self._gateway = llm_gateway
        self._max_retries = max_retries

    async def write(self, request: ContentWriteRequest, *, trace_id: str = "-") -> ContentWriteResult:
        before = count_placeholders(request.document_ast)
        messages: list[LLMMessage] = [
            LLMMessage(role="system", content=CONTENT_WRITER_SYSTEM_PROMPT),
            LLMMessage(
                role="user",
                content=build_writer_user_message(
                    user_goal=request.user_goal,
                    document_ast=ast_to_dict(request.document_ast),
                    context=request.context,
                    brand_profile=request.brand_profile.model_dump(mode="json")
                    if request.brand_profile
                    else None,
                    exemplars=request.exemplars,
                    learning_rules=request.learning_rules,
                    document_type=request.document_type,
                    deliverable_kind=request.deliverable_kind,
                    client_name=request.context.get("client_name"),
                ),
            ),
        ]

        last_error: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                response = await self._gateway.complete(messages, temperature=0.4)
                document_ast, metadata, document_type = parse_writer_response(response.content)
                after = count_placeholders(document_ast)
                if has_placeholders(document_ast):
                    raise ResponseParseError(
                        f"Writer left {after} placeholder(s) in AST; rewrite with full content"
                    )
                if document_type and "document_type" not in metadata:
                    metadata["document_type"] = document_type
                logger.info(
                    "document content written | trace_id=%s nodes=%d placeholders %d→%d attempt=%d",
                    trace_id,
                    document_ast.node_count,
                    before,
                    after,
                    attempt,
                )
                return ContentWriteResult(
                    document_ast=document_ast,
                    metadata=metadata,
                    placeholder_count_before=before,
                    placeholder_count_after=after,
                )
            except ResponseParseError as exc:
                last_error = exc
                logger.warning(
                    "content writer parse failed | trace_id=%s attempt=%d error=%s",
                    trace_id,
                    attempt,
                    exc,
                )
                messages.append(
                    LLMMessage(
                        role="user",
                        content=(
                            "Previous response invalid or still contains placeholders. "
                            "Return ONLY valid JSON AST with full consultant text and zero placeholders."
                        ),
                    )
                )

        raise ContentWriterError(
            f"Failed to write document content after {self._max_retries} attempts: {last_error}"
        )
