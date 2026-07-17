class LLMError(Exception):
    """Base exception for LLM Gateway errors."""


class LLMProviderError(LLMError):
    """Raised when the underlying LLM provider fails."""


class LLMConfigurationError(LLMError):
    """Raised when LLM Gateway is misconfigured."""


class LLMAuthenticationError(LLMProviderError):
    """Raised when API authentication fails."""


class LLMInsufficientCreditsError(LLMProviderError):
    """Raised when the provider rejects the request due to insufficient credits (e.g. 402)."""


class LLMRateLimitError(LLMProviderError):
    """Raised when the provider rate-limits requests."""


class LLMModelNotAvailableError(LLMProviderError):
    """Raised when the requested model is unavailable."""


# Errors where trying fallback models cannot help (same account/key).
NON_RETRYABLE_LLM_ERRORS: tuple[type[BaseException], ...] = (
    LLMAuthenticationError,
    LLMInsufficientCreditsError,
    LLMConfigurationError,
)
