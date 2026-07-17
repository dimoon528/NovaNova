import logging

import httpx
from fastapi import APIRouter, Request, Response, status
from minio import Minio

from app.core.config import get_settings
from app.database.postgres import check_postgres
from app.database.qdrant import check_qdrant
from app.database.redis import check_redis

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


def check_minio() -> tuple[bool, str]:
    settings = get_settings()
    try:
        client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key,
            secret_key=settings.minio_secret_key,
            secure=settings.minio_secure,
        )
        client.list_buckets()
        return True, "ok"
    except Exception as exc:
        logger.warning("MinIO health check failed: %s", exc)
        return False, str(exc)


async def check_whisper() -> tuple[str, str]:
    """Return (status, detail). status: up | down | disabled."""
    settings = get_settings()
    if not getattr(settings, "transcription_enabled", False):
        return "disabled", "TRANSCRIPTION_ENABLED=false"
    base = (getattr(settings, "transcription_base_url", "") or "").rstrip("/")
    if not base:
        return "down", "TRANSCRIPTION_BASE_URL empty"
    # OpenAI-compatible servers often expose /models; fall back to base.
    candidates = [f"{base}/models", base.removesuffix("/v1") + "/health", base]
    last_error = "unreachable"
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            for url in candidates:
                try:
                    response = await client.get(url)
                    if response.status_code < 500:
                        return "up", f"ok ({response.status_code} {url})"
                    last_error = f"HTTP {response.status_code} {url}"
                except Exception as exc:
                    last_error = str(exc)
    except Exception as exc:
        last_error = str(exc)
    logger.warning("Whisper health check failed: %s", last_error)
    return "down", last_error


def check_vision() -> tuple[str, str]:
    """Soft check — Vision uses OpenRouter, not a local service."""
    settings = get_settings()
    if not getattr(settings, "vision_enabled", False):
        return "disabled", "VISION_ENABLED=false"
    key = settings.openrouter_api_key or ""
    if not key or key == "change-me":
        return "degraded", "OPENROUTER_API_KEY not configured"
    return "up", f"model={getattr(settings, 'vision_model', '')}"


async def build_readiness_payload(request: Request) -> dict:
    settings = get_settings()

    postgres_ok, postgres_msg = await check_postgres(settings)
    redis_ok, redis_msg = await check_redis(settings)
    qdrant_ok, qdrant_msg = check_qdrant(settings)
    minio_ok, minio_msg = check_minio()
    whisper_status, whisper_msg = await check_whisper()
    vision_status, vision_msg = check_vision()

    services = {
        "postgres": {"status": "up" if postgres_ok else "down", "detail": postgres_msg},
        "redis": {"status": "up" if redis_ok else "down", "detail": redis_msg},
        "qdrant": {"status": "up" if qdrant_ok else "down", "detail": qdrant_msg},
        "minio": {"status": "up" if minio_ok else "down", "detail": minio_msg},
        "whisper": {"status": whisper_status, "detail": whisper_msg},
        "vision": {"status": vision_status, "detail": vision_msg},
    }

    # Core infra must be up. Whisper is required only when transcription is enabled.
    # Vision degraded does not block ready (OpenRouter outage ≠ process unhealthy).
    required_up = ["postgres", "redis", "qdrant", "minio"]
    if whisper_status != "disabled":
        required_up.append("whisper")

    all_up = all(services[name]["status"] == "up" for name in required_up)
    trace_id = getattr(request.state, "trace_id", "-")

    return {
        "status": "ready" if all_up else "not_ready",
        "service": "ai-employee-os",
        "environment": settings.app_env,
        "trace_id": trace_id,
        "services": services,
    }


def build_liveness_payload(request: Request) -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "service": "ai-employee-os",
        "environment": settings.app_env,
        "trace_id": getattr(request.state, "trace_id", "-"),
    }


# Backward-compatible alias used by older imports/tests.
async def build_health_payload(request: Request) -> dict:
    return await build_readiness_payload(request)


@router.get("/health")
async def health(request: Request) -> dict:
    """Liveness probe — process is up."""
    return build_liveness_payload(request)


@router.get("/ready")
async def ready(request: Request, response: Response) -> dict:
    """Readiness probe — dependencies are reachable."""
    payload = await build_readiness_payload(request)
    if payload["status"] != "ready":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return payload
