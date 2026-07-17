from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_debug: bool = True
    app_secret_key: str = "change-me"

    api_host: str = "0.0.0.0"
    api_port: int = 8000

    database_url: str = "postgresql+asyncpg://ai_employee:change-me@localhost:5432/ai_employee_os"
    redis_url: str = "redis://localhost:6379/0"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None

    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_secure: bool = False
    minio_bucket: str = "artifacts"

    openrouter_api_key: str = "change-me"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    default_llm_model: str = "deepseek/deepseek-chat"
    fallback_llm_model: str = "anthropic/claude-sonnet-4"
    secondary_fallback_llm_model: str = "openai/gpt-4o-mini"

    log_level: str = "INFO"

    memory_enabled: bool = True
    redis_memory_ttl: int = 3600
    qdrant_collection: str = "knowledge"

    skills_enabled: bool = True

    # Stage 7 — multimodal input (Vision via OpenRouter; Whisper local by default)
    vision_enabled: bool = True
    vision_model: str = "openai/gpt-4o-mini"
    # Local Whisper in compose: http://whisper:8000/v1 — aligned with compose default
    transcription_enabled: bool = True
    transcription_base_url: str = "http://whisper:8000/v1"
    transcription_api_key: str = "local"
    transcription_model: str = "Systran/faster-whisper-small"
    attachment_max_chars: int = 30000

    # Stage 8 — durable stores + ops alerts
    checkpoint_ttl_seconds: int = 60 * 60 * 24 * 7
    execution_store_ttl_seconds: int = 60 * 60 * 24 * 7
    alert_webhook_url: str = ""
    llm_cost_alert_usd_per_day: float = 50.0
    llm_error_alert_threshold: int = 20

    telegram_bot_token: str = ""
    telegram_enabled: bool = False

    # Stage 6 — agency archive (watcher off unless LLM budget is stable)
    agency_archive_path: str | None = None
    agency_archive_watch_enabled: bool = False
    agency_archive_watch_poll_seconds: int = 300

    security_enabled: bool = False
    security_rate_limit: int = 120
    security_rate_window_seconds: int = 60

    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    run_migrations_on_startup: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
