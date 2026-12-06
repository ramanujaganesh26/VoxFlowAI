"""Shared Pydantic schemas for API health and structured errors."""

from datetime import datetime

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Consistent structured error payload."""

    error_code: str
    detail: str


class HealthResponse(BaseModel):
    """Service health and local LLM readiness snapshot."""

    status: str
    app_name: str
    database_ok: bool
    timezone: str
    llm_provider: str
    llm_model: str
    ollama_reachable: bool
    ollama_model_available: bool
    timestamp_utc: datetime
