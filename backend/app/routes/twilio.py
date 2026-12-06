"""Twilio Programmable Voice webhook routes (TwiML Gather/Say, Status, and Test Calls)."""

import asyncio
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.agents.receptionist import ReceptionistAgent
from app.config import Settings, get_settings, normalize_e164_phone
from app.database import get_db
from app.providers import LLMProvider, ProviderError
from app.routes.voice import resolve_llm_provider
from app.schemas.call import OutboundTestCallRequest, OutboundTestCallResponse
from app.security import enforce_rate_limit, require_admin_access
from app.services.booking import BookingError
from app.services.call_session import CallSessionService
from app.services.telephony import (
    TwilioTelephonyService,
    assistant_ended_call,
    get_telephony_status,
    is_goodbye_utterance,
)

router = APIRouter(prefix="/api/v1/twilio", tags=["Twilio Telephony"])

TERMINAL_CALL_STATUSES = {"completed", "busy", "no-answer", "failed", "canceled"}


def _xml_response(twiml: str) -> Response:
    return Response(content=twiml, media_type="application/xml")


def _absolute_webhook_url(path: str, settings: Settings) -> str:
    base = settings.public_base_url.strip().rstrip("/")
    return f"{base}{path}" if base else path


def _build_voice_callback_url(
    endpoint: str,
    turn_seq: int,
    settings: Settings,
    business_slug: str | None = None,
    vftok: str | None = None,
) -> str:
    """Build absolute webhook callback URL preserving business_slug and optional outbound vftok."""
    slug_q = f"&business_slug={business_slug}" if business_slug else ""
    tok_q = f"&vftok={vftok}" if vftok else ""
    return _absolute_webhook_url(f"{endpoint}?turn_seq={turn_seq}{slug_q}{tok_q}", settings)


def _assert_twilio_session_scope(
    session_svc: CallSessionService,
    call_sid: str,
    business_slug: str | None,
) -> None:
    """Ensure CallSid exists on twilio_voice channel and matches scoped business_slug."""
    session = session_svc.get_session(call_sid)
    if session.channel != "twilio_voice":
        raise HTTPException(status_code=403, detail="Invalid channel for Twilio webhook.")
    if business_slug and business_slug.strip() and session.business.slug != business_slug.strip().lower():
        raise HTTPException(status_code=403, detail="CallSid does not belong to the requested business.")


def _handle_silence_retry(
    db: Session,
    call_sid: str,
    turn_seq: int,
    settings: Settings,
    business_slug: str | None = None,
    vftok: str | None = None,
) -> Response:
    session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
    session = session_svc.get_session(call_sid)
    session.silence_retry_count += 1
    db.commit()

    if session.silence_retry_count > settings.twilio_max_silence_retries:
        closing = (
            "I still couldn't hear anything on the line. Please feel free to call back "
            "whenever you're ready. Goodbye!"
        )
        session_svc.end_session(call_sid, reason="silence_timeout")
        return _xml_response(TwilioTelephonyService.build_hangup_twiml(closing, settings))

    prompt = "I didn't quite catch that. Could you please tell me how I can help you today?"
    twiml = TwilioTelephonyService.build_gather_twiml(
        prompt_text=prompt,
        action_url=_build_voice_callback_url("/api/v1/twilio/voice/gather", turn_seq, settings, business_slug, vftok),
        silence_url=_build_voice_callback_url("/api/v1/twilio/voice/silence", turn_seq, settings, business_slug, vftok),
        settings=settings,
    )
    return _xml_response(twiml)


@router.get("/status")
def twilio_status(settings: Settings = Depends(get_settings)) -> dict:
    """Report Twilio configuration status without exposing credentials."""
    status_obj = get_telephony_status(settings)
    return {
        "enabled": status_obj.enabled,
        "provider": status_obj.provider,
        "validate_signature": status_obj.validate_signature,
        "voice_language": status_obj.voice_language,
        "tts_voice": status_obj.tts_voice,
        "record_calls_by_default": status_obj.record_calls_by_default,
        "public_base_url_configured": status_obj.public_base_url_configured,
        "outbound_test_enabled": status_obj.outbound_test_enabled,
        "authorized_test_numbers_count": status_obj.authorized_test_numbers_count,
        "note": status_obj.note,
    }


@router.post("/voice/inbound")
async def twilio_inbound_call(
    request: Request,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    provider: LLMProvider = Depends(resolve_llm_provider),
) -> Response:
    """Handle incoming Twilio voice call: validate signature, disclose AI identity, and Gather speech."""
    enforce_rate_limit(request, "twilio_inbound", settings.api_rate_limit_per_minute)
    form_data = await request.form()
    params = dict(form_data)
    TwilioTelephonyService.validate_signature(request, params, settings, db=db)
    vftok = str(request.query_params.get("vftok") or "").strip() or None

    call_sid = str(params.get("CallSid") or "").strip()
    if not call_sid:
        raise HTTPException(status_code=422, detail="Missing Twilio CallSid parameter.")

    caller_phone = str(params.get("From") or "").strip() or None
    call_status = str(params.get("CallStatus") or "in-progress").strip()

    session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
    idem_key = f"twilio:inbound:{call_sid}"
    cached = session_svc.get_idempotent_response(idem_key)
    if cached and cached.get("twiml"):
        return _xml_response(cached["twiml"])

    session, resumed = session_svc.start_or_resume_session(
        business_slug=business_slug,
        channel="twilio_voice",
        external_call_sid=call_sid,
        caller_phone=caller_phone,
        llm_provider=provider.provider_name,
        llm_model=provider.model_name,
    )
    session.last_call_status = call_status
    db.commit()

    greeting = session.business.greeting_disclosure
    if resumed and session.last_user_turn_sequence > 0:
        greeting = "Welcome back to our automated AI receptionist. How can I continue helping you today?"

    next_seq = session.last_user_turn_sequence + 1
    twiml = TwilioTelephonyService.build_gather_twiml(
        prompt_text=greeting,
        action_url=_build_voice_callback_url("/api/v1/twilio/voice/gather", next_seq, settings, business_slug, vftok),
        silence_url=_build_voice_callback_url("/api/v1/twilio/voice/silence", next_seq, settings, business_slug, vftok),
        settings=settings,
    )
    session_svc.store_idempotent_response(
        provider="twilio_voice",
        idempotency_key=idem_key,
        call_session_id=session.id,
        endpoint="twilio_inbound",
        response_payload={"twiml": twiml},
    )
    db.commit()
    return _xml_response(twiml)


@router.post("/voice/gather")
async def twilio_gather_speech(
    request: Request,
    turn_seq: int = Query(default=1, ge=1),
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    provider: LLMProvider = Depends(resolve_llm_provider),
) -> Response:
    """Process Twilio <Gather> SpeechResult through ReceptionistAgent & BookingEngine."""
    enforce_rate_limit(request, "twilio_gather", settings.api_rate_limit_per_minute)
    form_data = await request.form()
    params = dict(form_data)
    TwilioTelephonyService.validate_signature(request, params, settings, db=db)
    vftok = str(request.query_params.get("vftok") or "").strip() or None

    call_sid = str(params.get("CallSid") or "").strip()
    if not call_sid:
        raise HTTPException(status_code=422, detail="Missing Twilio CallSid parameter.")

    session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
    _assert_twilio_session_scope(session_svc, call_sid, business_slug)

    if turn_seq > settings.twilio_max_conversation_turns:
        closing = "We have reached the maximum length for this automated call. Please call back if you need further assistance. Goodbye!"
        session_svc.end_session(call_sid, reason="turn_limit")
        return _xml_response(TwilioTelephonyService.build_hangup_twiml(closing, settings))

    speech_result = str(params.get("SpeechResult") or "").strip()
    if not speech_result:
        return _handle_silence_retry(
            db=db,
            call_sid=call_sid,
            turn_seq=turn_seq,
            settings=settings,
            business_slug=business_slug,
            vftok=vftok,
        )

    idem_key = f"twilio:gather:{call_sid}:seq-{turn_seq}"
    cached = session_svc.get_idempotent_response(idem_key)
    if cached and cached.get("twiml"):
        return _xml_response(cached["twiml"])

    try:
        agent = ReceptionistAgent(
            db=db,
            provider=provider,
            default_business_slug=settings.default_business_slug,
            temperature=settings.ollama_temperature,
        )
        turn_started = time.perf_counter()
        result = await asyncio.wait_for(
            agent.handle_user_turn(
                session_identifier=call_sid,
                user_message=speech_result,
                turn_sequence=turn_seq,
                idempotency_key=f"twilio-turn:{call_sid}:{turn_seq}",
            ),
            timeout=settings.twilio_webhook_llm_timeout_seconds,
        )
        tts_build_start = time.perf_counter()
        reply_text = result["assistant_message"]
        booking_ref = result.get("booking_reference")

        session = session_svc.get_session(call_sid)
        session.silence_retry_count = 0
        db.commit()

        should_hangup = (
            (is_goodbye_utterance(speech_result) and result["status"] != "awaiting_confirmation")
            or assistant_ended_call(reply_text, booking_ref)
        )
        if should_hangup:
            session_svc.end_session(call_sid, reason="caller_ended")
            twiml = TwilioTelephonyService.build_hangup_twiml(reply_text, settings)
        else:
            next_seq = turn_seq + 1
            twiml = TwilioTelephonyService.build_gather_twiml(
                prompt_text=reply_text,
                action_url=_build_voice_callback_url(
                    "/api/v1/twilio/voice/gather", next_seq, settings, business_slug, vftok
                ),
                silence_url=_build_voice_callback_url(
                    "/api/v1/twilio/voice/silence", next_seq, settings, business_slug, vftok
                ),
                settings=settings,
            )

        tts_ms = int((time.perf_counter() - tts_build_start) * 1000)
        if result.get("turn_index") is not None:
            session_svc.update_turn_tts_latency(call_sid, result["turn_index"], tts_ms)

        session_svc.store_idempotent_response(
            provider="twilio_voice",
            idempotency_key=idem_key,
            call_session_id=session.id,
            endpoint="twilio_gather",
            response_payload={"twiml": twiml, "total_ms": int((time.perf_counter() - turn_started) * 1000)},
        )
        db.commit()
        return _xml_response(twiml)

    except (asyncio.TimeoutError, ProviderError, BookingError, Exception):
        db.rollback()
        fallback = (
            "I'm experiencing a brief technical delay accessing our scheduling system. "
            "No appointment was changed. Please repeat your request in a moment."
        )
        twiml = TwilioTelephonyService.build_gather_twiml(
            prompt_text=fallback,
            action_url=_build_voice_callback_url(
                "/api/v1/twilio/voice/gather", turn_seq + 1, settings, business_slug, vftok
            ),
            silence_url=_build_voice_callback_url(
                "/api/v1/twilio/voice/silence", turn_seq + 1, settings, business_slug, vftok
            ),
            settings=settings,
        )
        return _xml_response(twiml)


@router.post("/voice/silence")
async def twilio_silence_handler(
    request: Request,
    turn_seq: int = Query(default=1, ge=1),
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Handle Twilio <Gather> silence timeout with bounded retries and polite hangup."""
    form_data = await request.form()
    params = dict(form_data)
    TwilioTelephonyService.validate_signature(request, params, settings, db=db)
    vftok = str(request.query_params.get("vftok") or "").strip() or None

    call_sid = str(params.get("CallSid") or "").strip()
    if not call_sid:
        raise HTTPException(status_code=422, detail="Missing Twilio CallSid parameter.")

    session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
    _assert_twilio_session_scope(session_svc, call_sid, business_slug)

    return _handle_silence_retry(
        db=db,
        call_sid=call_sid,
        turn_seq=turn_seq,
        settings=settings,
        business_slug=business_slug,
        vftok=vftok,
    )


@router.post("/voice/status")
async def twilio_call_status_callback(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Persist Twilio call status updates and call duration when calls end or drop."""
    form_data = await request.form()
    params = dict(form_data)
    TwilioTelephonyService.validate_signature(request, params, settings, db=db)

    call_sid = str(params.get("CallSid") or "").strip()
    if not call_sid:
        raise HTTPException(status_code=422, detail="Missing Twilio CallSid parameter.")

    call_status = str(params.get("CallStatus") or "").strip().lower()
    raw_duration = str(params.get("CallDuration") or "").strip()
    duration_seconds = int(raw_duration) if raw_duration.isdigit() else None

    session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
    try:
        session = session_svc.get_session(call_sid)
    except BookingError:
        return {"ok": True, "call_sid": call_sid, "call_status": call_status, "tracked": False}

    session.last_call_status = call_status or session.last_call_status
    if duration_seconds is not None:
        session.duration_seconds = duration_seconds

    if call_status in TERMINAL_CALL_STATUSES and session.status not in {"completed", "disconnected"}:
        reason = "caller_ended" if call_status == "completed" else call_status
        session_svc.end_session(
            call_sid,
            reason=reason,
            duration_seconds=duration_seconds,
            last_call_status=call_status,
        )
    else:
        db.commit()

    return {"ok": True, "call_sid": call_sid, "call_status": call_status, "tracked": True}


@router.post(
    "/voice/outbound-test",
    response_model=OutboundTestCallResponse,
    dependencies=[Depends(require_admin_access)],
)
async def trigger_authorized_outbound_test_call(
    request: Request,
    payload: OutboundTestCallRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    provider: LLMProvider = Depends(resolve_llm_provider),
) -> OutboundTestCallResponse:
    """Trigger an outbound test call strictly restricted to explicitly authorized test numbers."""
    normalized_target = normalize_e164_phone(
        payload.to_number, default_country_code=settings.default_country_dial_code()
    )
    enforce_rate_limit(
        request,
        "twilio_outbound",
        settings.outbound_call_rate_limit_per_minute,
        extra_key=normalized_target or "invalid",
    )
    result = TwilioTelephonyService.place_authorized_test_call(
        to_number=payload.to_number,
        business_slug=payload.business_slug,
        db=db,
        settings=settings,
    )
    # Pre-warm Ollama while phone is ringing so the first speech turn meets Twilio's 15s limit.
    warmup_fn = getattr(provider, "warmup", None)
    if callable(warmup_fn):
        asyncio.create_task(warmup_fn())
    return OutboundTestCallResponse.model_validate(result)


@router.get(
    "/voice/calls/{call_sid}",
    dependencies=[Depends(require_admin_access)],
)
def get_twilio_call_live_state(
    call_sid: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Return live status, transcript, duration, and booking reference for an outbound/inbound call."""
    session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
    session = session_svc.get_session(call_sid)
    state = session_svc.load_state(session)
    visible_turns = [
        {
            "turn_index": t.turn_index,
            "role": t.role,
            "content": t.content,
            "latency_ms": t.latency_ms,
            "llm_latency_ms": t.llm_latency_ms,
            "created_at_utc": t.created_at_utc.isoformat(),
        }
        for t in session.turns
        if t.role in {"user", "assistant"} and t.content
    ]
    return {
        "call_sid": session.external_call_sid,
        "session_uuid": session.session_uuid,
        "channel": session.channel,
        "is_real_telephone_call": session.is_real_telephone_call,
        "business_slug": session.business.slug,
        "status": session.status,
        "last_call_status": session.last_call_status,
        "duration_seconds": session.duration_seconds,
        "booking_reference": state.get("confirmed_booking_reference"),
        "summary": session.summary,
        "turns": visible_turns,
    }


@router.post(
    "/voice/calls/{call_sid}/hangup",
    dependencies=[Depends(require_admin_access)],
)
def hangup_twilio_call(
    call_sid: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Manually hang up an active/ringing Twilio test call from the testing UI."""
    return TwilioTelephonyService.hangup_call(call_sid=call_sid, db=db, settings=settings)
