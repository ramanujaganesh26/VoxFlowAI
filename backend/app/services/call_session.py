"""Persistent call session, turn transcript, idempotency, and recovery manager."""

from datetime import datetime
import json
from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.business import Business
from app.models.call import CallSession, ConversationTurn, WebhookIdempotencyEvent
from app.models.types import utc_now
from app.services.booking import BookingError

DEFAULT_COLLECTED_STATE: dict[str, Any] = {
    "intent": None,
    "caller_name": None,
    "caller_phone": None,
    "service_code": None,
    "service_name": None,
    "preferred_date": None,
    "preferred_time": None,
    "last_availability_result": None,
    "verified_open_slot": None,
    "last_found_booking": None,
    "awaiting_confirmation_for": None,
    "confirmed_booking_reference": None,
    "known_booking_references": [],
}


class CallSessionService:
    """Manages CallSession lifecycle, turn persistence, idempotency, and crash recovery."""

    def __init__(self, db: Session, default_business_slug: str = "aarogya-clinic") -> None:
        self.db = db
        self.default_business_slug = default_business_slug

    def _get_business(self, business_slug: str | None) -> Business:
        slug = (business_slug or self.default_business_slug).strip().lower()
        business = self.db.scalar(
            select(Business)
            .options(selectinload(Business.hours), selectinload(Business.services))
            .where(Business.slug == slug)
        )
        if business is None:
            raise BookingError("BUSINESS_NOT_FOUND", f"Business '{slug}' was not found.", 404)
        return business

    def load_state(self, session: CallSession) -> dict[str, Any]:
        """Parse persisted JSON collected state with defaults."""
        base = dict(DEFAULT_COLLECTED_STATE)
        base["known_booking_references"] = []
        if session.collected_state_json:
            try:
                parsed = json.loads(session.collected_state_json)
                if isinstance(parsed, dict):
                    base.update(parsed)
            except json.JSONDecodeError:
                pass
        return base

    def save_state(self, session: CallSession, state: dict[str, Any]) -> None:
        """Persist updated collected state snapshot onto CallSession."""
        session.collected_state_json = json.dumps(state, ensure_ascii=False)
        if state.get("caller_name"):
            session.caller_name = str(state["caller_name"])
        if state.get("caller_phone"):
            session.caller_phone = str(state["caller_phone"])

    def start_or_resume_session(
        self,
        business_slug: str | None = None,
        channel: str = "api",
        external_call_sid: str | None = None,
        caller_phone: str | None = None,
        caller_name: str | None = None,
        llm_provider: str = "ollama",
        llm_model: str = "qwen2.5:7b",
    ) -> tuple[CallSession, bool]:
        """Create a new CallSession or recover an existing one matching external_call_sid."""
        cleaned_sid = external_call_sid.strip() if external_call_sid and external_call_sid.strip() else None
        if cleaned_sid:
            existing = self.db.scalar(
                select(CallSession)
                .options(
                    selectinload(CallSession.turns),
                    selectinload(CallSession.business).selectinload(Business.hours),
                    selectinload(CallSession.business).selectinload(Business.services),
                )
                .execution_options(populate_existing=True)
                .where(CallSession.external_call_sid == cleaned_sid)
            )
            if existing is not None:
                if existing.status == "disconnected":
                    existing.status = "active"
                    self.db.commit()
                    self.db.refresh(existing)
                return existing, True

        business = self._get_business(business_slug)
        initial_state = dict(DEFAULT_COLLECTED_STATE)
        initial_state["known_booking_references"] = []
        initial_state["caller_name"] = caller_name.strip() if caller_name and caller_name.strip() else None
        initial_state["caller_phone"] = caller_phone.strip() if caller_phone and caller_phone.strip() else None

        session = CallSession(
            session_uuid=str(uuid.uuid4()),
            external_call_sid=cleaned_sid,
            channel=channel,
            is_real_telephone_call=(channel == "twilio_voice"),
            business_id=business.id,
            status="active",
            caller_phone=initial_state["caller_phone"],
            caller_name=initial_state["caller_name"],
            llm_provider=llm_provider,
            llm_model=llm_model,
            disclosure_delivered=True,
            collected_state_json=json.dumps(initial_state, ensure_ascii=False),
            last_user_turn_sequence=0,
        )
        self.db.add(session)
        self.db.flush()

        greeting_turn = ConversationTurn(
            call_session_id=session.id,
            turn_index=1,
            role="assistant",
            content=business.greeting_disclosure,
        )
        self.db.add(greeting_turn)
        self.db.commit()

        loaded = self.get_session(session.session_uuid)
        return loaded, False

    def get_session(self, identifier: str) -> CallSession:
        """Load CallSession by session_uuid or external_call_sid with fresh turn history."""
        stmt = (
            select(CallSession)
            .options(
                selectinload(CallSession.turns),
                selectinload(CallSession.business).selectinload(Business.hours),
                selectinload(CallSession.business).selectinload(Business.services),
            )
            .execution_options(populate_existing=True)
            .where((CallSession.session_uuid == identifier) | (CallSession.external_call_sid == identifier))
        )
        session = self.db.scalar(stmt)
        if session is None:
            raise BookingError("SESSION_NOT_FOUND", f"Call session '{identifier}' was not found.", 404)
        return session

    def list_sessions(self, limit: int = 50) -> list[CallSession]:
        """List recent persisted call sessions."""
        stmt = (
            select(CallSession)
            .options(selectinload(CallSession.business))
            .order_by(CallSession.started_at_utc.desc())
            .limit(limit)
        )
        return list(self.db.scalars(stmt))

    def append_turn(
        self,
        session: CallSession,
        role: str,
        content: str,
        tool_name: str | None = None,
        tool_call_id: str | None = None,
        tool_args: dict[str, Any] | list[dict[str, Any]] | None = None,
        tool_result: dict[str, Any] | None = None,
        latency_ms: int | None = None,
        stt_latency_ms: int | None = None,
        llm_latency_ms: int | None = None,
        tts_latency_ms: int | None = None,
    ) -> ConversationTurn:
        """Append an ordered turn to SQLite conversation_turns."""
        current_max = self.db.scalar(
            select(func.max(ConversationTurn.turn_index)).where(
                ConversationTurn.call_session_id == session.id
            )
        )
        next_index = (current_max or 0) + 1
        turn = ConversationTurn(
            call_session_id=session.id,
            turn_index=next_index,
            role=role,
            content=content,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            tool_args_json=json.dumps(tool_args, ensure_ascii=False) if tool_args is not None else None,
            tool_result_json=json.dumps(tool_result, ensure_ascii=False) if tool_result is not None else None,
            latency_ms=latency_ms,
            stt_latency_ms=stt_latency_ms,
            llm_latency_ms=llm_latency_ms,
            tts_latency_ms=tts_latency_ms,
        )
        self.db.add(turn)
        self.db.flush()
        return turn

    def update_turn_tts_latency(self, identifier: str, turn_index: int, tts_latency_ms: int) -> None:
        """Persist measured browser/client TTS synthesis latency for an assistant turn."""
        session = self.get_session(identifier)
        for turn in session.turns:
            if turn.turn_index == turn_index:
                turn.tts_latency_ms = tts_latency_ms
                self.db.commit()
                return
        raise BookingError("TURN_NOT_FOUND", f"Turn {turn_index} not found on session '{identifier}'.", 404)

    def get_idempotent_response(self, idempotency_key: str) -> dict[str, Any] | None:
        """Return previously stored JSON response for an idempotency key, if present."""
        record = self.db.scalar(
            select(WebhookIdempotencyEvent).where(
                WebhookIdempotencyEvent.idempotency_key == idempotency_key
            )
        )
        if record is None:
            return None
        return json.loads(record.response_json)

    def store_idempotent_response(
        self,
        provider: str,
        idempotency_key: str,
        call_session_id: int | None,
        endpoint: str,
        response_payload: dict[str, Any],
        status_code: int = 200,
    ) -> None:
        """Persist idempotent endpoint result."""
        existing = self.db.scalar(
            select(WebhookIdempotencyEvent).where(
                WebhookIdempotencyEvent.idempotency_key == idempotency_key
            )
        )
        if existing is not None:
            return
        event = WebhookIdempotencyEvent(
            provider=provider,
            idempotency_key=idempotency_key,
            call_session_id=call_session_id,
            endpoint=endpoint,
            status_code=status_code,
            response_json=json.dumps(response_payload, ensure_ascii=False),
        )
        self.db.add(event)
        self.db.flush()

    def build_factual_summary(self, session: CallSession, state: dict[str, Any]) -> str:
        """Build a grounded summary strictly from stored session state and tool outcomes."""
        caller = state.get("caller_name") or session.caller_name or "Unknown caller"
        service = state.get("service_name") or "unspecified service"
        ref = state.get("confirmed_booking_reference")
        pref_date = state.get("preferred_date")
        pref_time = state.get("preferred_time")

        if ref:
            return (
                f"Caller: {caller}. Service: {service}. "
                f"Slot: {pref_date or 'N/A'} {pref_time or ''}. "
                f"Confirmed booking reference: {ref}."
            ).strip()
        if state.get("awaiting_confirmation_for"):
            return (
                f"Caller: {caller}. Service: {service}. "
                f"Call ended before explicit confirmation was completed."
            )
        return f"Caller: {caller}. Inquiry handled without saving a new appointment."

    def end_session(
        self,
        identifier: str,
        reason: str = "caller_ended",
        duration_seconds: int | None = None,
        last_call_status: str | None = None,
    ) -> CallSession:
        """Close or mark a call session disconnected and persist duration & grounded summary."""
        session = self.get_session(identifier)
        state = self.load_state(session)
        cleaned_reason = reason.strip().lower()
        session.status = (
            "disconnected"
            if cleaned_reason in {"disconnect", "disconnected", "dropped", "timeout", "silence_timeout", "busy", "no-answer", "failed", "canceled"}
            else "completed"
        )
        now = utc_now()
        session.ended_at_utc = session.ended_at_utc or now
        if duration_seconds is not None:
            session.duration_seconds = duration_seconds
        elif session.duration_seconds is None and session.started_at_utc:
            session.duration_seconds = max(0, int((now - session.started_at_utc).total_seconds()))
        if last_call_status:
            session.last_call_status = last_call_status
        session.summary = self.build_factual_summary(session, state)
        self.db.commit()
        return self.get_session(session.session_uuid)

    def recover_session(self, identifier: str) -> CallSession:
        """Reactivate a disconnected session while preserving all turns and collected state."""
        session = self.get_session(identifier)
        if session.status in {"disconnected", "failed"}:
            session.status = "active"
            session.ended_at_utc = None
            self.db.commit()
            session = self.get_session(session.session_uuid)
        return session
