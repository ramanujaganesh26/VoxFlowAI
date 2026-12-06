"""Conversational voice-session endpoints driving the AI Receptionist & BookingEngine."""

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from sqlalchemy.orm import Session

from app.agents.receptionist import ReceptionistAgent
from app.config import Settings, get_settings
from app.database import get_db
from app.models.call import CallSession
from app.providers import LLMProvider, get_llm_provider
from app.schemas.call import (
    TurnTtsMetricRequest,
    VoiceSessionEndRequest,
    VoiceSessionEndResponse,
    VoiceSessionStartRequest,
    VoiceSessionStartResponse,
    VoiceTranscriptionResponse,
    VoiceTurnRequest,
    VoiceTurnResponse,
)
from app.security import enforce_rate_limit, require_admin_access
from app.services.booking import BookingError
from app.services.call_session import CallSessionService
from app.services.speech import transcribe_audio_bytes

router = APIRouter(
    prefix="/api/v1/voice",
    tags=["Voice Receptionist"],
    dependencies=[Depends(require_admin_access)],
)


def resolve_llm_provider(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> LLMProvider:
    """Dependency allowing test override via app.state.llm_provider_override or settings default."""
    override = getattr(request.app.state, "llm_provider_override", None)
    if override is not None:
        return override
    return get_llm_provider(settings)


def _assert_non_telephone_session(
    session: CallSession,
    expected_business_slug: str | None = None,
) -> None:
    """Block browser/API voice routes from hijacking or inspecting real Twilio PSTN sessions."""
    if session.channel == "twilio_voice" or session.is_real_telephone_call:
        raise BookingError(
            "CHANNEL_ISOLATION_VIOLATION",
            "Telephone call sessions cannot be accessed through browser voice endpoints.",
            403,
        )
    if (
        expected_business_slug
        and expected_business_slug.strip()
        and session.business.slug != expected_business_slug.strip().lower()
    ):
        raise BookingError("SESSION_NOT_FOUND", "Call session was not found for this business.", 404)


@router.post("/sessions", response_model=VoiceSessionStartResponse, status_code=status.HTTP_201_CREATED)
def start_or_resume_voice_session(
    request: Request,
    payload: VoiceSessionStartRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    provider: LLMProvider = Depends(resolve_llm_provider),
) -> VoiceSessionStartResponse:
    """Start a new local/browser receptionist session with AI disclosure, or resume browser SID."""
    enforce_rate_limit(request, "voice_session_start", settings.api_rate_limit_per_minute)

    service = CallSessionService(db, default_business_slug=settings.default_business_slug)
    if payload.external_call_sid and payload.external_call_sid.strip():
        try:
            existing = service.get_session(payload.external_call_sid.strip())
            _assert_non_telephone_session(existing, expected_business_slug=payload.business_slug)
        except BookingError as exc:
            if exc.error_code != "SESSION_NOT_FOUND":
                raise

    session, resumed = service.start_or_resume_session(
        business_slug=payload.business_slug,
        channel=payload.channel,
        external_call_sid=payload.external_call_sid,
        caller_phone=payload.caller_phone,
        caller_name=payload.caller_name,
        llm_provider=provider.provider_name,
        llm_model=provider.model_name,
    )
    state = service.load_state(session)
    if resumed and session.turns:
        last_assistant = next(
            (t.content for t in reversed(session.turns) if t.role == "assistant" and t.content),
            session.business.greeting_disclosure,
        )
        assistant_msg = f"Welcome back. Continuing our conversation: {last_assistant}"
    else:
        assistant_msg = session.business.greeting_disclosure

    return VoiceSessionStartResponse(
        session_uuid=session.session_uuid,
        external_call_sid=session.external_call_sid,
        business_slug=session.business.slug,
        business_name=session.business.name,
        timezone=session.business.timezone,
        status=session.status,
        disclosure_delivered=session.disclosure_delivered,
        assistant_message=assistant_msg,
        collected_state=state,
    )


@router.post("/sessions/{identifier}/turns", response_model=VoiceTurnResponse)
async def send_voice_turn(
    request: Request,
    identifier: str,
    payload: VoiceTurnRequest,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    provider: LLMProvider = Depends(resolve_llm_provider),
) -> VoiceTurnResponse:
    """Send a caller utterance to the AI receptionist and execute any required booking tools."""
    enforce_rate_limit(request, "voice_turn", settings.api_rate_limit_per_minute)
    service = CallSessionService(db, default_business_slug=settings.default_business_slug)
    session = service.get_session(identifier)
    _assert_non_telephone_session(session, expected_business_slug=business_slug)

    agent = ReceptionistAgent(
        db=db,
        provider=provider,
        default_business_slug=settings.default_business_slug,
        temperature=settings.ollama_temperature,
    )
    result = await agent.handle_user_turn(
        session_identifier=session.session_uuid,
        user_message=payload.message,
        turn_sequence=payload.turn_sequence,
        idempotency_key=payload.idempotency_key,
        stt_latency_ms=payload.stt_latency_ms,
    )
    return VoiceTurnResponse.model_validate(result)


@router.post("/sessions/{identifier}/turns/{turn_index}/tts-latency")
def record_turn_tts_latency(
    identifier: str,
    turn_index: int,
    payload: TurnTtsMetricRequest,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Persist measured local TTS synthesis/playback latency on an assistant turn."""
    service = CallSessionService(db, default_business_slug=settings.default_business_slug)
    session = service.get_session(identifier)
    _assert_non_telephone_session(session, expected_business_slug=business_slug)
    service.update_turn_tts_latency(session.session_uuid, turn_index, payload.tts_latency_ms)
    return {"ok": True, "session": session.session_uuid, "turn_index": turn_index, "tts_latency_ms": payload.tts_latency_ms}


@router.post("/transcribe", response_model=VoiceTranscriptionResponse)
async def transcribe_browser_audio(
    request: Request,
    file: UploadFile = File(...),
    settings: Settings = Depends(get_settings),
) -> VoiceTranscriptionResponse:
    """Transcribe bounded local microphone audio via Faster-Whisper (CPU INT8, zero paid APIs)."""
    enforce_rate_limit(request, "voice_transcribe", settings.api_rate_limit_per_minute)

    max_bytes = settings.max_audio_upload_bytes
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise BookingError("PAYLOAD_TOO_LARGE", "Audio upload exceeds maximum allowed size.", 413)
        chunks.append(chunk)

    result = transcribe_audio_bytes(
        audio_bytes=b"".join(chunks),
        filename=file.filename or "recording.webm",
        model_size=settings.whisper_model_size,
        max_bytes=max_bytes,
    )
    return VoiceTranscriptionResponse.model_validate(result)


@router.post("/sessions/{identifier}/recover", response_model=VoiceSessionStartResponse)
def recover_voice_session(
    identifier: str,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VoiceSessionStartResponse:
    """Recover a disconnected browser/API session along with persisted conversational state."""
    service = CallSessionService(db, default_business_slug=settings.default_business_slug)
    session = service.get_session(identifier)
    _assert_non_telephone_session(session, expected_business_slug=business_slug)
    session = service.recover_session(session.session_uuid)
    state = service.load_state(session)
    last_assistant = next(
        (t.content for t in reversed(session.turns) if t.role == "assistant" and t.content),
        session.business.greeting_disclosure,
    )
    return VoiceSessionStartResponse(
        session_uuid=session.session_uuid,
        external_call_sid=session.external_call_sid,
        business_slug=session.business.slug,
        business_name=session.business.name,
        timezone=session.business.timezone,
        status=session.status,
        disclosure_delivered=session.disclosure_delivered,
        assistant_message=last_assistant,
        collected_state=state,
    )


@router.post("/sessions/{identifier}/end", response_model=VoiceSessionEndResponse)
def end_voice_session(
    identifier: str,
    payload: VoiceSessionEndRequest,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VoiceSessionEndResponse:
    """End or mark a browser/API session disconnected and persist a grounded summary."""
    service = CallSessionService(db, default_business_slug=settings.default_business_slug)
    session = service.get_session(identifier)
    _assert_non_telephone_session(session, expected_business_slug=business_slug)
    session = service.end_session(session.session_uuid, reason=payload.reason)
    return VoiceSessionEndResponse(
        session_uuid=session.session_uuid,
        status=session.status,
        summary=session.summary or "",
        ended_at_utc=session.ended_at_utc or session.updated_at_utc,
    )
