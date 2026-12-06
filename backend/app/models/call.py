"""ORM models for persistent call sessions, conversation turns, and idempotency."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.types import UTCDateTime, utc_now

if TYPE_CHECKING:
    from app.models.appointment import Appointment
    from app.models.business import Business


class CallSession(Base):
    """Persistent conversational session keyed by UUID and optional Twilio CallSid."""

    __tablename__ = "call_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    session_uuid: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    external_call_sid: Mapped[str | None] = mapped_column(
        String(128), unique=True, nullable=True, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), default="api")
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="active", index=True)
    caller_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    caller_name: Mapped[str | None] = mapped_column(String(160), nullable=True)

    llm_provider: Mapped[str] = mapped_column(String(32), default="ollama")
    llm_model: Mapped[str] = mapped_column(String(80), default="qwen2.5:7b")
    disclosure_delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    collected_state_json: Mapped[str] = mapped_column(Text, default="{}")
    last_user_turn_sequence: Mapped[int] = mapped_column(Integer, default=0)
    silence_retry_count: Mapped[int] = mapped_column(Integer, default=0)
    last_call_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_real_telephone_call: Mapped[bool] = mapped_column(Boolean, default=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    ended_at_utc: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)

    business: Mapped["Business"] = relationship(back_populates="call_sessions")
    turns: Mapped[list["ConversationTurn"]] = relationship(
        back_populates="call_session",
        cascade="all, delete-orphan",
        order_by="ConversationTurn.turn_index",
    )
    appointments: Mapped[list["Appointment"]] = relationship(back_populates="call_session")


class ConversationTurn(Base):
    """Ordered turn record inside a CallSession enabling crash/restart recovery."""

    __tablename__ = "conversation_turns"
    __table_args__ = (UniqueConstraint("call_session_id", "turn_index", name="uq_session_turn_idx"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    call_session_id: Mapped[int] = mapped_column(
        ForeignKey("call_sessions.id", ondelete="CASCADE"), index=True
    )
    turn_index: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(24))
    content: Mapped[str] = mapped_column(Text, default="")
    tool_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tool_call_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tool_args_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    tool_result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stt_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    llm_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tts_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)

    call_session: Mapped["CallSession"] = relationship(back_populates="turns")


class WebhookIdempotencyEvent(Base):
    """Stores processed request/webhook keys to reject or replay duplicate submissions safely."""

    __tablename__ = "webhook_idempotency_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), default="api")
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    call_session_id: Mapped[int | None] = mapped_column(
        ForeignKey("call_sessions.id", ondelete="SET NULL"), nullable=True
    )
    endpoint: Mapped[str] = mapped_column(String(128))
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    response_json: Mapped[str] = mapped_column(Text)
    created_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
