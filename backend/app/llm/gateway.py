import logging
import time
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging import trace_id_var
from app.llm.exceptions import LLMError, LLMProviderError, NON_RETRYABLE_LLM_ERRORS
from app.llm.interfaces.provider import LLMProvider
from app.llm.models import LLMMessage, LLMRequest, LLMResponse
from app.llm.providers.openrouter import OpenRouterProvider

logger = logging.getLogger(__name__)


class LLMGateway:
    """Single entry point for all LLM interactions."""

    def __init__(self, provider: LLMProvider, settings: Settings | None = None) -> None:
        self._provider = provider
        self._settings = settings or get_settings()

    async def chat(self, request: LLMRequest) -> LLMResponse:
        primary_model = request.model or self._settings.default_llm_model
        models = _build_model_chain(
            primary_model,
            self._settings.fallback_llm_model,
            self._settings.secondary_fallback_llm_model,
        )

        last_error: LLMProviderError | None = None
        for index, model in enumerate(models):
            try:
                return await self._invoke(
                    request,
                    model,
                    used_fallback=index > 0,
                    model_failed=models[index - 1] if index > 0 else None,
                )
            except NON_RETRYABLE_LLM_ERRORS:
                # Auth / credits / misconfig — fallback models will not help.
                raise
            except LLMProviderError as exc:
                last_error = exc
                if index < len(models) - 1:
                    trace_id = trace_id_var.get()
                    logger.warning(
                        "model failed, trying fallback | model_failed=%s fallback_model=%s trace_id=%s error=%s",
                        model,
                        models[index + 1],
                        trace_id,
                        str(exc),
                    )
        if last_error is not None:
            raise last_error
        raise LLMProviderError("No LLM models configured")

    async def complete(
        self,
        messages: list[LLMMessage],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> LLMResponse:
        request = LLMRequest(
            messages=messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            metadata=metadata or {},
        )
        return await self.chat(request)

    async def vision(
        self,
        prompt: str,
        images: list[tuple[bytes, str]],
        *,
        model: str | None = None,
        system: str | None = None,
        max_tokens: int | None = 1200,
    ) -> str:
        """Describe/analyze images with a multimodal model. ``images`` = (bytes, mime)."""
        import base64

        parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for data, mime in images:
            b64 = base64.b64encode(data).decode("ascii")
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime or 'image/jpeg'};base64,{b64}"},
                }
            )

        messages: list[LLMMessage] = []
        if system:
            messages.append(LLMMessage(role="system", content=system))
        messages.append(LLMMessage(role="user", content_parts=parts))

        response = await self.chat(
            LLMRequest(
                messages=messages,
                model=model or getattr(self._settings, "vision_model", None),
                temperature=0.3,
                max_tokens=max_tokens,
            )
        )
        return response.content

    async def _invoke(
        self,
        request: LLMRequest,
        model: str,
        *,
        used_fallback: bool,
        model_failed: str | None = None,
    ) -> LLMResponse:
        trace_id = trace_id_var.get()
        started = time.perf_counter()
        log_extra = {
            "trace_id": trace_id,
            "model": model,
            "used_fallback": used_fallback,
            "model_failed": model_failed,
            "fallback_model": model if used_fallback else None,
        }

        invocation_request = request.model_copy(update={"model": model})

        logger.info(
            "LLM request started | trace_id=%s model=%s messages=%d",
            trace_id,
            model,
            len(request.messages),
        )

        try:
            response = await self._provider.chat(invocation_request)
            latency_ms = response.latency_ms or (time.perf_counter() - started) * 1000
            logger.info(
                "LLM request succeeded | trace_id=%s model=%s latency_ms=%.2f "
                "prompt_tokens=%d completion_tokens=%d total_tokens=%d",
                trace_id,
                response.model,
                latency_ms,
                response.usage.prompt_tokens,
                response.usage.completion_tokens,
                response.usage.total_tokens,
            )
            try:
                from app.observability.cost_alerts import get_cost_alert_tracker

                get_cost_alert_tracker().record_success(
                    model=response.model or model,
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    trace_id=trace_id,
                )
            except Exception:
                pass
            response.metadata = {
                **request.metadata,
                **response.metadata,
                "trace_id": trace_id,
                "used_fallback": used_fallback,
                "model_failed": model_failed,
                "fallback_model": model if used_fallback else None,
            }
            return response
        except LLMError as exc:
            latency_ms = (time.perf_counter() - started) * 1000
            logger.error(
                "LLM request failed | trace_id=%s model=%s latency_ms=%.2f error=%s",
                trace_id,
                model,
                latency_ms,
                str(exc),
                extra=log_extra,
            )
            try:
                from app.observability.cost_alerts import get_cost_alert_tracker

                get_cost_alert_tracker().record_error(error=str(exc), trace_id=trace_id)
            except Exception:
                pass
            raise
        except Exception as exc:
            latency_ms = (time.perf_counter() - started) * 1000
            logger.error(
                "LLM request failed | trace_id=%s model=%s latency_ms=%.2f error=%s",
                trace_id,
                model,
                latency_ms,
                str(exc),
                extra=log_extra,
            )
            try:
                from app.observability.cost_alerts import get_cost_alert_tracker

                get_cost_alert_tracker().record_error(error=str(exc), trace_id=trace_id)
            except Exception:
                pass
            raise LLMProviderError(str(exc)) from exc


def _build_model_chain(primary: str, *fallbacks: str | None) -> list[str]:
    chain: list[str] = []
    for model in (primary, *fallbacks):
        if model and model not in chain:
            chain.append(model)
    return chain


def create_llm_gateway(settings: Settings | None = None) -> LLMGateway:
    settings = settings or get_settings()
    provider = OpenRouterProvider(settings)
    return LLMGateway(provider, settings)
