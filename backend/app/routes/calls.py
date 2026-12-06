"""Call history, transcripts, and session recovery inspection endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.schemas.call import CallSessionDetailOut, CallSessionOut, ConversationTurnOut
from app.security import require_admin_access
from app.services.booking import BookingError
from app.services.call_session import CallSessionService

router = APIRouter(prefix="/api/v1/calls", tags=["Calls"], dependencies=[Depends(require_admin_access)])


@router.get("", response_model=list[CallSessionOut])
def list_call_sessions(
    limit: int = Query(default=50, ge=1, le=200),
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[CallSessionOut]:
    """List persisted conversational call sessions with optional business scoping."""
    service = CallSessionService(db, default_business_slug=settings.default_business_slug)
    sessions = service.list_sessions(limit=limit)
    cleaned_slug = business_slug.strip().lower() if business_slug and business_slug.strip() else None
    if cleaned_slug:
        sessions = [s for s in sessions if s.business.slug == cleaned_slug]
    return [
        CallSessionOut(
            session_uuid=s.session_uuid,
            external_call_sid=s.external_call_sid,
            channel=s.channel,
            is_real_telephone_call=s.is_real_telephone_call,
            business_slug=s.business.slug,
            status=s.status,
            last_call_status=s.last_call_status,
            duration_seconds=s.duration_seconds,
            silence_retry_count=s.silence_retry_count,
            caller_name=s.caller_name,
            caller_phone=s.caller_phone,
            llm_provider=s.llm_provider,
            llm_model=s.llm_model,
            disclosure_delivered=s.disclosure_delivered,
            summary=s.summary,
            started_at_utc=s.started_at_utc,
            ended_at_utc=s.ended_at_utc,
            updated_at_utc=s.updated_at_utc,
        )
        for s in sessions
    ]


@router.get("/{identifier}", response_model=CallSessionDetailOut)
def get_call_session(
    identifier: str,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CallSessionDetailOut:
    """Retrieve full persisted transcript and state snapshot by session_uuid or CallSid."""
    service = CallSessionService(db, default_business_slug=settings.default_business_slug)
    session = service.get_session(identifier)
    if business_slug and business_slug.strip() and session.business.slug != business_slug.strip().lower():
        raise BookingError("SESSION_NOT_FOUND", f"Call session '{identifier}' was not found.", 404)
    state = service.load_state(session)
    return CallSessionDetailOut(
        session_uuid=session.session_uuid,
        external_call_sid=session.external_call_sid,
        channel=session.channel,
        is_real_telephone_call=session.is_real_telephone_call,
        business_slug=session.business.slug,
        status=session.status,
        last_call_status=session.last_call_status,
        duration_seconds=session.duration_seconds,
        silence_retry_count=session.silence_retry_count,
        caller_name=session.caller_name,
        caller_phone=session.caller_phone,
        llm_provider=session.llm_provider,
        llm_model=session.llm_model,
        disclosure_delivered=session.disclosure_delivered,
        summary=session.summary,
        started_at_utc=session.started_at_utc,
        ended_at_utc=session.ended_at_utc,
        updated_at_utc=session.updated_at_utc,
        collected_state=state,
        turns=[ConversationTurnOut.model_validate(t) for t in session.turns],
    )
