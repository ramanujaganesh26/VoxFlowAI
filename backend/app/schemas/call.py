"""Pydantic schemas for conversational call sessions, turns, and recovery."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class VoiceSessionStartRequest(BaseModel):
    """Start or resume a local/browser receptionist call session."""

    business_slug: str | None = None
    channel: str = Field(default="api", pattern="^(api|browser)$")
    external_call_sid: str | None = Field(default=None, max_length=128)
    caller_phone: str | None = Field(default=None, max_length=32)
    caller_name: str | None = Field(default=None, max_length=160)


class VoiceSessionStartResponse(BaseModel):
    """Initial greeting (with mandatory AI disclosure) and session metadata."""

    session_uuid: str
    external_call_sid: str | None = None
    business_slug: str
    business_name: str
    timezone: str
    status: str
    disclosure_delivered: bool
    assistant_message: str
    collected_state: dict[str, Any]


class VoiceTurnRequest(BaseModel):
    """One caller utterance inside an active or recovered session."""

    message: str = Field(min_length=1, max_length=4000)
    turn_sequence: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=128)
    stt_latency_ms: int | None = Field(default=None, ge=0)


class ToolExecutionRecord(BaseModel):
    """Audit record of a real backend tool executed during an assistant turn."""

    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any]


class VoiceTurnResponse(BaseModel):
    """Assistant response paired with deterministic tool trace, state snapshot, and latencies."""

    session_uuid: str
    turn_index: int | None = None
    status: str
    assistant_message: str
    tool_executions: list[ToolExecutionRecord] = Field(default_factory=list)
    collected_state: dict[str, Any]
    booking_reference: str | None = None
    latency_ms: int
    stt_latency_ms: int | None = None
    llm_latency_ms: int | None = None
    tts_latency_ms: int | None = None
    replayed_idempotent: bool = False


class VoiceTranscriptionResponse(BaseModel):
    """Local Faster-Whisper transcription result."""

    text: str
    language: str
    language_probability: float
    stt_latency_ms: int
    model: str


class TurnTtsMetricRequest(BaseModel):
    """Record measured browser TTS synthesis/playback latency on a turn."""

    tts_latency_ms: int = Field(ge=0, le=120000)


class OutboundTestCallRequest(BaseModel):
    """Restricted outbound test call request targeting an explicitly authorized test number."""

    to_number: str = Field(min_length=8, max_length=24, description="E.164 phone number in TWILIO_AUTHORIZED_TEST_NUMBERS")
    business_slug: str | None = None


class OutboundTestCallResponse(BaseModel):
    """Result of an authorized outbound Twilio test call initiation."""

    call_sid: str
    to_number: str
    from_number: str
    status: str
    session_uuid: str


class VoiceSessionEndRequest(BaseModel):
    """End or mark a session disconnected politely."""

    reason: str = Field(default="caller_ended", max_length=64)


class VoiceSessionEndResponse(BaseModel):
    """Closed session summary."""

    session_uuid: str
    status: str
    summary: str
    ended_at_utc: datetime


class ConversationTurnOut(BaseModel):
    """Single persisted turn inside a session transcript."""

    turn_index: int
    role: str
    content: str
    tool_name: str | None = None
    tool_args_json: str | None = None
    tool_result_json: str | None = None
    latency_ms: int | None = None
    stt_latency_ms: int | None = None
    llm_latency_ms: int | None = None
    tts_latency_ms: int | None = None
    created_at_utc: datetime

    model_config = ConfigDict(from_attributes=True)


class CallSessionOut(BaseModel):
    """Summary of a persisted call session."""

    session_uuid: str
    external_call_sid: str | None = None
    channel: str
    is_real_telephone_call: bool = False
    business_slug: str
    status: str
    last_call_status: str | None = None
    duration_seconds: int | None = None
    silence_retry_count: int = 0
    caller_name: str | None = None
    caller_phone: str | None = None
    llm_provider: str
    llm_model: str
    disclosure_delivered: bool
    summary: str | None = None
    started_at_utc: datetime
    ended_at_utc: datetime | None = None
    updated_at_utc: datetime


class CallSessionDetailOut(CallSessionOut):
    """Full recoverable call session including state snapshot and turns."""

    collected_state: dict[str, Any]
    turns: list[ConversationTurnOut]
