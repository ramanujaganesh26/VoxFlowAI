"""Optional Anthropic Claude LLM provider adapter (inactive unless configured)."""

from typing import Any

from app.providers.base import (
    LLMMessage,
    LLMProvider,
    LLMResponse,
    LLMToolDefinition,
    ProviderError,
)


class ClaudeProvider(LLMProvider):
    """Optional paid external provider reserved for configurable multi-provider routing."""

    provider_name = "claude"

    def __init__(self, api_key: str, model_name: str = "claude-sonnet-4-20250514") -> None:
        self.api_key = api_key.strip()
        self.model_name = model_name

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[LLMToolDefinition] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        if not self.api_key:
            raise ProviderError(
                "PROVIDER_NOT_CONFIGURED",
                "Anthropic Claude provider is not configured. Set ANTHROPIC_API_KEY or use local Ollama.",
            )
        raise ProviderError(
            "PROVIDER_DEFERRED",
            "Anthropic Claude HTTP adapter is deferred in Phases 1-3; use local Ollama (qwen2.5:7b).",
        )

    async def health_check(self) -> dict[str, Any]:
        return {"reachable": bool(self.api_key), "model_available": bool(self.api_key), "models": []}
