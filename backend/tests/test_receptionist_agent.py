"""Tests for ReceptionistAgent tool loop, confirmation gate, hallucination guard, and recovery."""

from datetime import datetime
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.agents.receptionist import ReceptionistAgent
from app.providers.base import (
    LLMMessage,
    LLMProvider,
    LLMResponse,
    LLMToolDefinition,
    ToolCallRequest,
)
from app.seed import seed_default_businesses
from app.services.booking import BookingEngine
from app.services.call_session import CallSessionService


class ScriptedLLMProvider(LLMProvider):
    """Deterministic test provider simulating real multi-step tool-calling LLM behavior."""

    provider_name = "scripted-test"
    model_name = "qwen2.5:7b-test"

    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[list[LLMMessage]] = []

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[LLMToolDefinition] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.calls.append(messages)
        return self.handler(messages)

    async def health_check(self) -> dict[str, Any]:
        return {"reachable": True, "model_available": True, "models": [self.model_name]}


@pytest.mark.asyncio
async def test_receptionist_blocks_premature_unconfirmed_booking_then_books_after_confirmation(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Even if an LLM tries to pass confirmed_by_caller=True on Turn 1, backend blocks until caller confirms."""
    session_svc = CallSessionService(db_session)
    call_session, _ = session_svc.start_or_resume_session(
        business_slug="aarogya-clinic",
        channel="api",
        external_call_sid="CA-TEST-001",
    )
    assert call_session.disclosure_delivered is True

    def handler(messages: list[LLMMessage]) -> LLMResponse:
        last = messages[-1]
        if last.role == "user" and "book" in last.content.lower():
            # Eager LLM attempts create_booking immediately without summarizing first!
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_1",
                        name="create_booking",
                        arguments={
                            "customer_name": "Rohan Das",
                            "service": "general-consultation",
                            "date": "2026-12-08",
                            "start_time": "10:00",
                            "confirmed_by_caller": True,
                        },
                    )
                ],
                raw_model="test",
                latency_ms=10,
            )
        if last.role == "tool" and "CALLER_CONFIRMATION_REQUIRED" in last.content:
            return LLMResponse(
                content=(
                    "10:00 AM on 2026-12-08 is available for a General Consultation for Rohan Das. "
                    "Please confirm if you would like me to book this appointment."
                ),
                tool_calls=[],
                raw_model="test",
                latency_ms=10,
            )
        if last.role == "user" and "yes" in last.content.lower():
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_2",
                        name="create_booking",
                        arguments={
                            "customer_name": "Rohan Das",
                            "service": "general-consultation",
                            "date": "2026-12-08",
                            "start_time": "10:00",
                            "confirmed_by_caller": True,
                        },
                    )
                ],
                raw_model="test",
                latency_ms=10,
            )
        if last.role == "tool" and '"booking_reference"' in last.content:
            import json

            parsed = json.loads(last.content)
            ref = parsed["data"]["booking_reference"]
            return LLMResponse(
                content=f"Your appointment is confirmed! Your booking reference is {ref}.",
                tool_calls=[],
                raw_model="test",
                latency_ms=10,
            )
        return LLMResponse(content="How can I assist you?", tool_calls=[], raw_model="test", latency_ms=5)

    agent = ReceptionistAgent(
        db=db_session,
        provider=ScriptedLLMProvider(handler),
        now_provider=lambda: fixed_now_utc,
    )

    # Turn 1: Ask to book without confirming
    turn1 = await agent.handle_user_turn(
        call_session.session_uuid,
        "Hi, I am Rohan Das. Please book General Consultation on 2026-12-08 at 10:00 AM.",
        turn_sequence=1,
    )
    assert turn1["booking_reference"] is None
    assert turn1["status"] == "awaiting_confirmation"
    assert turn1["tool_executions"][0]["result"]["error_code"] == "CALLER_CONFIRMATION_REQUIRED"
    assert BookingEngine(db_session).find_booking(customer_name="Rohan Das") == []

    # Turn 2: Caller explicitly confirms
    turn2 = await agent.handle_user_turn(
        call_session.session_uuid,
        "Yes, please confirm and book it.",
        turn_sequence=2,
    )
    assert turn2["booking_reference"] is not None
    assert turn2["booking_reference"].startswith("VF-20261208-")
    assert turn2["booking_reference"] in turn2["assistant_message"]
    assert len(BookingEngine(db_session).find_booking(customer_name="Rohan Das")) == 1


@pytest.mark.asyncio
async def test_receptionist_rejects_fabricated_booking_reference(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Hallucination scrubber strips invented VF- references if no booking tool succeeded."""
    session_svc = CallSessionService(db_session)
    call_session, _ = session_svc.start_or_resume_session(business_slug="aarogya-clinic")

    def fake_hallucinating_handler(_messages: list[LLMMessage]) -> LLMResponse:
        return LLMResponse(
            content="All set! Your booking reference is VF-20261208-FAKE.",
            tool_calls=[],
            raw_model="test",
            latency_ms=5,
        )

    agent = ReceptionistAgent(
        db=db_session,
        provider=ScriptedLLMProvider(fake_hallucinating_handler),
        now_provider=lambda: fixed_now_utc,
    )
    result = await agent.handle_user_turn(call_session.session_uuid, "Book me tomorrow at 10 AM.")
    assert "VF-20261208-FAKE" not in result["assistant_message"]
    assert "No booking has been finalized" in result["assistant_message"]


@pytest.mark.asyncio
async def test_receptionist_sanitizes_premature_booked_claim_without_db_save(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Scrubber rewrites false 'you have been booked' claims if create_booking never ran."""
    session_svc = CallSessionService(db_session)
    call_session, _ = session_svc.start_or_resume_session(business_slug="aarogya-clinic")

    def premature_claim_handler(_messages: list[LLMMessage]) -> LLMResponse:
        return LLMResponse(
            content="You have been booked for General Consultation on 2026-12-11 at 11:00 AM. Is this correct?",
            tool_calls=[],
            raw_model="test",
            latency_ms=5,
        )

    agent = ReceptionistAgent(
        db=db_session,
        provider=ScriptedLLMProvider(premature_claim_handler),
        now_provider=lambda: fixed_now_utc,
    )
    result = await agent.handle_user_turn(call_session.session_uuid, "Can I book General Consultation?")
    assert "you have been booked" not in result["assistant_message"].lower()
    assert "available to book" in result["assistant_message"].lower()


def test_conversation_recovery_across_disconnect_and_new_db_session(
    api_client: TestClient,
) -> None:
    """CallSession persists across disconnect/restart and resumes with full state & transcript via CallSid."""

    def recovery_handler(messages: list[LLMMessage]) -> LLMResponse:
        last = messages[-1]
        system_msg = messages[0].content
        if last.role == "user" and "consultation" in last.content.lower():
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_avail",
                        name="check_availability",
                        arguments={
                            "service": "general-consultation",
                            "date": "2026-12-10",
                            "preferred_time": "11:00",
                        },
                    )
                ],
                raw_model="test",
                latency_ms=8,
            )
        if last.role == "tool":
            import json

            data = json.loads(last.content)
            if "booking_reference" in last.content:
                ref = data["data"]["booking_reference"]
                return LLMResponse(
                    content=f"Confirmed! Booking reference: {ref}.",
                    tool_calls=[],
                    raw_model="test",
                    latency_ms=8,
                )
            return LLMResponse(
                content="11:00 AM on 2026-12-10 is available. Shall I confirm this appointment for Meera Nair?",
                tool_calls=[],
                raw_model="test",
                latency_ms=8,
            )
        if last.role == "user" and "yes" in last.content.lower():
            # Verify recovered state was injected into system prompt after disconnect!
            assert "Meera Nair" in system_msg
            assert "2026-12-10" in system_msg
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_book",
                        name="create_booking",
                        arguments={
                            "customer_name": "Meera Nair",
                            "service": "general-consultation",
                            "date": "2026-12-10",
                            "start_time": "11:00",
                            "confirmed_by_caller": True,
                        },
                    )
                ],
                raw_model="test",
                latency_ms=8,
            )
        return LLMResponse(content="How may I help?", tool_calls=[], raw_model="test", latency_ms=5)

    api_client.app.state.llm_provider_override = ScriptedLLMProvider(recovery_handler)
    try:
        # 1. Start session with external_call_sid
        start_resp = api_client.post(
            "/api/v1/voice/sessions",
            json={
                "business_slug": "aarogya-clinic",
                "channel": "browser",
                "external_call_sid": "SID-RECOVER-99",
                "caller_name": "Meera Nair",
            },
        )
        assert start_resp.status_code == 201
        sess_uuid = start_resp.json()["session_uuid"]
        assert "automated AI receptionist" in start_resp.json()["assistant_message"]

        # 2. First turn checks availability and enters awaiting_confirmation
        t1 = api_client.post(
            f"/api/v1/voice/sessions/{sess_uuid}/turns",
            json={"message": "I need a General Consultation on 2026-12-10 at 11:00 AM.", "turn_sequence": 1, "idempotency_key": "turn-1"},
        )
        assert t1.status_code == 200
        assert t1.json()["status"] == "awaiting_confirmation"

        # 3. Duplicate turn replay with same idempotency_key returns cached response cleanly
        t1_dup = api_client.post(
            f"/api/v1/voice/sessions/{sess_uuid}/turns",
            json={"message": "I need a General Consultation on 2026-12-10 at 11:00 AM.", "turn_sequence": 1, "idempotency_key": "turn-1"},
        )
        assert t1_dup.status_code == 200
        assert t1_dup.json()["replayed_idempotent"] is True

        # 4. Simulate disconnect mid-call
        disc = api_client.post(
            f"/api/v1/voice/sessions/{sess_uuid}/end",
            json={"reason": "disconnected"},
        )
        assert disc.status_code == 200
        assert disc.json()["status"] == "disconnected"

        # 5. Reconnect using external_call_sid (simulating caller calling back / page reload)
        resumed = api_client.post(
            "/api/v1/voice/sessions",
            json={
                "business_slug": "aarogya-clinic",
                "channel": "browser",
                "external_call_sid": "SID-RECOVER-99",
            },
        )
        assert resumed.status_code == 201
        assert resumed.json()["session_uuid"] == sess_uuid
        assert resumed.json()["status"] == "active"
        assert resumed.json()["collected_state"]["caller_name"] == "Meera Nair"
        assert resumed.json()["collected_state"]["awaiting_confirmation_for"] is not None

        # 6. Caller confirms after recovery -> booking commits!
        t2 = api_client.post(
            f"/api/v1/voice/sessions/{sess_uuid}/turns",
            json={"message": "Yes, confirm please.", "turn_sequence": 2},
        )
        assert t2.status_code == 200
        ref = t2.json()["booking_reference"]
        assert ref is not None and ref.startswith("VF-20261210-")

        # 7. Inspect persisted call transcript
        call_detail = api_client.get(f"/api/v1/calls/{sess_uuid}")
        assert call_detail.status_code == 200
        assert len(call_detail.json()["turns"]) >= 5
    finally:
        api_client.app.state.llm_provider_override = None


@pytest.mark.asyncio
async def test_user_rejection_prevents_booking_and_stale_turn_rejected(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """When caller says 'No, wait', even an LLM calling create_booking(confirmed_by_caller=True) is blocked."""
    session_svc = CallSessionService(db_session)
    call_session, _ = session_svc.start_or_resume_session(business_slug="aarogya-clinic")

    def handler(messages: list[LLMMessage]) -> LLMResponse:
        last = messages[-1]
        if last.role == "user" and "10:00" in last.content:
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="t1",
                        name="check_availability",
                        arguments={"service": "general-consultation", "date": "2026-12-08", "preferred_time": "10:00"},
                    )
                ],
                raw_model="test",
                latency_ms=5,
            )
        if last.role == "tool" and "CALLER_CONFIRMATION_REQUIRED" not in last.content:
            return LLMResponse(
                content="10:00 AM on 2026-12-08 is available for Sid Verma. Please confirm to book.",
                tool_calls=[],
                raw_model="test",
                latency_ms=5,
            )
        if last.role == "user" and "no" in last.content.lower():
            # Misbehaving LLM tries to book anyway when caller declined!
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="t2",
                        name="create_booking",
                        arguments={
                            "customer_name": "Sid Verma",
                            "service": "general-consultation",
                            "date": "2026-12-08",
                            "start_time": "10:00",
                            "confirmed_by_caller": True,
                        },
                    )
                ],
                raw_model="test",
                latency_ms=5,
            )
        return LLMResponse(
            content="Understood, I did not book that slot. What time works better for you?",
            tool_calls=[],
            raw_model="test",
            latency_ms=5,
        )

    agent = ReceptionistAgent(
        db=db_session,
        provider=ScriptedLLMProvider(handler),
        now_provider=lambda: fixed_now_utc,
    )

    t1 = await agent.handle_user_turn(
        call_session.session_uuid,
        "Check General Consultation for Sid Verma on 2026-12-08 at 10:00 AM.",
        turn_sequence=1,
    )
    assert t1["status"] == "awaiting_confirmation"

    t2 = await agent.handle_user_turn(
        call_session.session_uuid,
        "No, wait, don't book it yet.",
        turn_sequence=2,
    )
    assert t2["booking_reference"] is None
    assert t2["tool_executions"][0]["result"]["error_code"] == "CALLER_CONFIRMATION_REQUIRED"
    assert BookingEngine(db_session).find_booking(customer_name="Sid Verma") == []

    # Stale turn sequence rejected
    from app.services.booking import BookingError

    with pytest.raises(BookingError) as stale_err:
        await agent.handle_user_turn(call_session.session_uuid, "Retry", turn_sequence=2)
    assert stale_err.value.error_code == "STALE_OR_DUPLICATE_TURN"


@pytest.mark.asyncio
async def test_clinic_prompt_enforces_administrative_only_guardrail(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Verify clinic system prompt explicitly prohibits medical advice and diagnosis."""
    from app.agents.prompts import build_receptionist_system_prompt

    clinic = BookingEngine(db_session).get_business("aarogya-clinic")
    prompt = build_receptionist_system_prompt(clinic, {}, fixed_now_utc)
    assert "NEVER give medical advice" in prompt
    assert "Asia/Kolkata" in prompt


def test_ollama_provider_clears_content_when_serializing_tool_calls() -> None:
    """Ollama Qwen2.5 template ignores tool_calls if assistant content is non-empty; serializer must blank it."""
    from app.providers.ollama import OllamaProvider

    provider = OllamaProvider()
    msg = LLMMessage(
        role="assistant",
        content="Let me check availability for you.",
        tool_calls=[
            ToolCallRequest(
                id="call_1",
                name="check_availability",
                arguments={"service": "general-consultation", "date": "2026-12-10"},
            )
        ],
    )
    serialized = provider._serialize_message(msg)
    assert serialized["content"] == ""
    assert len(serialized["tool_calls"]) == 1
    assert serialized["tool_calls"][0]["function"]["name"] == "check_availability"


