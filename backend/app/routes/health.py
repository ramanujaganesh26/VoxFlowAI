"""Health and system readiness endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.models.types import utc_now
from app.providers import get_llm_provider
from app.schemas.common import HealthResponse

router = APIRouter(prefix="/api/v1", tags=["Health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HealthResponse:
    """Verify database connectivity and local Ollama model availability."""
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    provider = get_llm_provider(settings)
    llm_health = await provider.health_check()

    return HealthResponse(
        status="ok" if db_ok else "degraded",
        app_name=settings.app_name,
        database_ok=db_ok,
        timezone=settings.default_timezone,
        llm_provider=provider.provider_name,
        llm_model=provider.model_name,
        ollama_reachable=bool(llm_health.get("reachable", False)),
        ollama_model_available=bool(llm_health.get("model_available", False)),
        timestamp_utc=utc_now(),
    )
