"""Common LLM provider interface and normalized message/tool types."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class ProviderError(Exception):
    """Raised when an LLM provider fails or is misconfigured."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message


@dataclass(frozen=True)
class LLMToolDefinition:
    """Provider-neutral JSON Schema specification for an executable tool."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCallRequest:
    """Normalized tool call emitted by an LLM."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMMessage:
    """Normalized conversational message across providers."""

    role: str  # "system" | "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    tool_name: str | None = None
    tool_call_id: str | None = None


@dataclass(frozen=True)
class LLMResponse:
    """Normalized assistant completion returned by a provider."""

    content: str
    tool_calls: list[ToolCallRequest]
    raw_model: str
    latency_ms: int


class LLMProvider(ABC):
    """Common interface implemented by Ollama and optional external LLM providers."""

    provider_name: str
    model_name: str

    @abstractmethod
    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[LLMToolDefinition] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        """Generate the next assistant message or tool call(s)."""

    @abstractmethod
    async def health_check(self) -> dict[str, Any]:
        """Check whether the provider endpoint and configured model are ready."""
