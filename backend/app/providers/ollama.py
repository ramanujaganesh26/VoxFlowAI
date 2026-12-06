"""Local Ollama LLM provider with native tool calling support (Qwen2.5 default)."""

import json
import time
from typing import Any
import uuid

import httpx

from app.providers.base import (
    LLMMessage,
    LLMProvider,
    LLMResponse,
    LLMToolDefinition,
    ProviderError,
    ToolCallRequest,
)


def _parse_tool_arguments(raw_args: Any) -> dict[str, Any]:
    """Normalize Ollama tool arguments from dict or JSON string."""
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped:
            return {}
        try:
            parsed = json.loads(stripped)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


class OllamaProvider(LLMProvider):
    """Async Ollama REST provider communicating directly with /api/chat and /api/tags."""

    provider_name = "ollama"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model_name: str = "qwen2.5:7b",
        timeout_seconds: float = 60.0,
        num_ctx: int = 4096,
        num_predict: int = 220,
        keep_alive: str = "30m",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self.keep_alive = keep_alive

    def _serialize_message(self, msg: LLMMessage) -> dict[str, Any]:
        # Ollama's Qwen2.5 chat template skips .ToolCalls if .Content is non-empty (`if .Content ... else if .ToolCalls`).
        content = "" if (msg.role == "assistant" and msg.tool_calls) else (msg.content or "")
        payload: dict[str, Any] = {
            "role": msg.role,
            "content": content,
        }
        if msg.role == "assistant" and msg.tool_calls:
            payload["tool_calls"] = [
                {
                    "function": {
                        "name": tc.name,
                        "arguments": tc.arguments,
                    }
                }
                for tc in msg.tool_calls
            ]
        if msg.role == "tool" and msg.tool_name:
            payload["tool_name"] = msg.tool_name
        return payload

    def _serialize_tools(self, tools: list[LLMToolDefinition] | None) -> list[dict[str, Any]] | None:
        if not tools:
            return None
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in tools
        ]

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[LLMToolDefinition] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": [self._serialize_message(m) for m in messages],
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": temperature,
                "num_ctx": self.num_ctx,
                "num_predict": self.num_predict,
            },
        }
        serialized_tools = self._serialize_tools(tools)
        if serialized_tools:
            payload["tools"] = serialized_tools

        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(f"{self.base_url}/api/chat", json=payload)
        except httpx.RequestError as exc:
            raise ProviderError(
                "OLLAMA_UNREACHABLE",
                f"Local Ollama daemon unreachable ({type(exc).__name__}).",
            ) from exc

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        if response.status_code >= 400:
            raise ProviderError(
                "OLLAMA_API_ERROR",
                f"Ollama returned HTTP {response.status_code}.",
            )

        data = response.json()
        message_data = data.get("message") or {}
        content = (message_data.get("content") or "").strip()

        parsed_calls: list[ToolCallRequest] = []
        for idx, raw_call in enumerate(message_data.get("tool_calls") or []):
            fn = raw_call.get("function") or {}
            name = fn.get("name")
            if not name:
                continue
            parsed_calls.append(
                ToolCallRequest(
                    id=raw_call.get("id") or f"call_{idx}_{uuid.uuid4().hex[:8]}",
                    name=str(name),
                    arguments=_parse_tool_arguments(fn.get("arguments")),
                )
            )

        return LLMResponse(
            content=content,
            tool_calls=parsed_calls,
            raw_model=data.get("model") or self.model_name,
            latency_ms=elapsed_ms,
        )

    async def health_check(self) -> dict[str, Any]:
        """Verify local Ollama daemon reachability and whether the configured model exists."""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.get(f"{self.base_url}/api/tags")
            if response.status_code >= 400:
                return {"reachable": False, "model_available": False, "models": []}
            models = [m.get("name", "") for m in (response.json().get("models") or [])]
            target = self.model_name
            model_available = target in models or f"{target}:latest" in models
            return {
                "reachable": True,
                "model_available": model_available,
                "models": models,
            }
        except httpx.RequestError:
            return {"reachable": False, "model_available": False, "models": []}

    async def warmup(self) -> bool:
        """Pre-load the configured model in GPU VRAM so Twilio webhook turns avoid cold-start delays."""
        payload = {
            "model": self.model_name,
            "messages": [{"role": "user", "content": "hi"}],
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {"num_predict": 1, "num_ctx": self.num_ctx},
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(f"{self.base_url}/api/chat", json=payload)
            return resp.status_code < 400
        except httpx.RequestError:
            return False
