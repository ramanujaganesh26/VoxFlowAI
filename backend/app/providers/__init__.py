"""Provider registry and factory."""

from app.config import Settings
from app.providers.base import LLMProvider, ProviderError
from app.providers.claude import ClaudeProvider
from app.providers.gemini import GeminiProvider
from app.providers.ollama import OllamaProvider


def get_llm_provider(settings: Settings, provider_override: str | None = None) -> LLMProvider:
    """Instantiate the configured LLM provider using a unified interface."""
    name = (provider_override or settings.llm_provider or "ollama").strip().lower()
    if name == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            model_name=settings.ollama_model,
            timeout_seconds=settings.ollama_timeout_seconds,
            num_ctx=settings.ollama_num_ctx,
            num_predict=settings.ollama_num_predict,
            keep_alive=settings.ollama_keep_alive,
        )
    if name == "claude":
        return ClaudeProvider(
            api_key=settings.anthropic_api_key,
            model_name=settings.anthropic_model,
        )
    if name == "gemini":
        return GeminiProvider(
            api_key=settings.gemini_api_key,
            model_name=settings.gemini_model,
        )
    raise ProviderError("UNSUPPORTED_PROVIDER", f"Unsupported LLM provider '{name}'.")


__all__ = [
    "ClaudeProvider",
    "GeminiProvider",
    "LLMProvider",
    "OllamaProvider",
    "ProviderError",
    "get_llm_provider",
]
