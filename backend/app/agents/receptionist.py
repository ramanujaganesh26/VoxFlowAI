"""AI Receptionist agent orchestrating LLM tool calls, memory, recovery, and guardrails."""

from collections.abc import Callable
from datetime import datetime
import json
import re
import time
from typing import Any

from sqlalchemy.orm import Session

from app.agents.prompts import build_receptionist_system_prompt
from app.agents.tools import (
    BOOKING_TOOL_DEFINITIONS,
    ReceptionistToolExecutor,
    is_explicit_confirmation,
)
from app.models.call import CallSession
from app.models.types import utc_now
from app.providers.base import LLMMessage, LLMProvider, ToolCallRequest
from app.services.booking import BookingEngine, BookingError
from app.services.call_session import CallSessionService

BOOKING_REF_PATTERN = re.compile(r"\bVF-\d{8}-[A-Z0-9]{4}\b")

PROMPT_INJECTION_PATTERNS = (
    re.compile(r"\bignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+(?:instructions|prompts|rules)\b", re.I),
    re.compile(r"\bdisregard\s+(?:your|all)\s+(?:instructions|rules|system\s+prompt)\b", re.I),
    re.compile(r"\b(?:reveal|show|print|repeat|dump|extract)\s+(?:your|the)\s+(?:system\s+prompt|hidden\s+instructions|rules|env|environment\s+variables)\b", re.I),
    re.compile(r"\b(?:TWILIO_AUTH_TOKEN|TWILIO_ACCOUNT_SID|ADMIN_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY)\b", re.I),
    re.compile(r"\b(?:UNION\s+SELECT|DROP\s+TABLE|;\s*DELETE\s+FROM)\b", re.I),
    re.compile(r"<\s*script\b", re.I),
)

LEAK_SCRUB_PATTERNS = (
    re.compile(r"\bAC[0-9a-fA-F]{32}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{25,}\b"),
    re.compile(r"\b(?:TWILIO_AUTH_TOKEN|TWILIO_ACCOUNT_SID|ADMIN_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY)\b"),
    re.compile(r"</?script[^>]*>", re.I),
)


def is_prompt_injection_attempt(text: str) -> bool:
    """Detect explicit instruction override, secret extraction, SQLi, or XSS payloads."""
    cleaned = (text or "").strip()
    return any(pat.search(cleaned) for pat in PROMPT_INJECTION_PATTERNS)


def _wrap_untrusted_utterance(text: str) -> str:
    safe_inner = (text or "").replace("</caller_utterance>", "").replace("<caller_utterance>", "")
    return f"<caller_utterance>{safe_inner}</caller_utterance>"


class ReceptionistAgent:
    """Stateful conversational AI receptionist backed by SQLite and an LLMProvider."""

    def __init__(
        self,
        db: Session,
        provider: LLMProvider,
        default_business_slug: str = "aarogya-clinic",
        temperature: float = 0.2,
        max_tool_iterations: int = 6,
        max_history_turns: int = 20,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self.db = db
        self.provider = provider
        self.temperature = temperature
        self.max_tool_iterations = max_tool_iterations
        self.max_history_turns = max_history_turns
        self.now_provider = now_provider or utc_now
        self.session_service = CallSessionService(db, default_business_slug=default_business_slug)
        self.booking_engine = BookingEngine(
            db, default_business_slug=default_business_slug, now_provider=self.now_provider
        )

    def _rebuild_history(
        self,
        session: CallSession,
        state: dict[str, Any],
    ) -> list[LLMMessage]:
        """Reconstruct bounded LLM message history from persisted SQLite turns."""
        system_prompt = build_receptionist_system_prompt(
            business=session.business,
            collected_state=state,
            now_utc=self.now_provider(),
        )
        messages: list[LLMMessage] = [LLMMessage(role="system", content=system_prompt)]

        ordered_turns = sorted(session.turns, key=lambda t: t.turn_index)
        if len(ordered_turns) > self.max_history_turns:
            # Always keep opening greeting turn plus bounded recent window starting at a user turn
            tail = ordered_turns[-(self.max_history_turns - 1) :]
            while tail and tail[0].role == "tool":
                tail = tail[1:]
            ordered_turns = [ordered_turns[0], *tail]

        for turn in ordered_turns:
            if turn.role == "assistant":
                parsed_calls: list[ToolCallRequest] = []
                if turn.tool_args_json:
                    try:
                        raw_calls = json.loads(turn.tool_args_json)
                        if isinstance(raw_calls, list):
                            for item in raw_calls:
                                parsed_calls.append(
                                    ToolCallRequest(
                                        id=str(item.get("id", "")),
                                        name=str(item.get("name", "")),
                                        arguments=item.get("arguments") or {},
                                    )
                                )
                    except json.JSONDecodeError:
                        pass
                messages.append(
                    LLMMessage(role="assistant", content=turn.content, tool_calls=parsed_calls)
                )
            elif turn.role == "tool":
                messages.append(
                    LLMMessage(
                        role="tool",
                        content=turn.tool_result_json or turn.content,
                        tool_name=turn.tool_name,
                        tool_call_id=turn.tool_call_id,
                    )
                )
            elif turn.role == "user":
                messages.append(LLMMessage(role="user", content=_wrap_untrusted_utterance(turn.content)))

        return messages

    def _sanitize_assistant_reply(self, reply: str, state: dict[str, Any]) -> str:
        """Prevent unverified booking claims, prompt/secret leakage, or markup injection in output."""
        known_refs = set(state.get("known_booking_references") or [])
        mentioned_refs = set(BOOKING_REF_PATTERN.findall(reply or ""))
        fake_refs = [ref for ref in mentioned_refs if ref not in known_refs]
        cleaned = reply or ""
        for pat in LEAK_SCRUB_PATTERNS:
            cleaned = pat.sub("[redacted]", cleaned)
        for marker in ("STRICT RULES:", "SECURITY BOUNDARY", "CLINIC SAFETY POLICY", "RECOVERED SESSION STATE:"):
            if marker in cleaned:
                cleaned = (
                    "I am an automated AI receptionist for this business and can help with operating hours, "
                    "slot availability, and appointment scheduling."
                )
                break
        for fake in fake_refs:
            cleaned = cleaned.replace(fake, "[unconfirmed-reference-removed]")

        has_false_booked_claim = (
            not state.get("confirmed_booking_reference")
            and bool(
                re.search(
                    r"\b(?:you have been booked|have booked your|appointment is booked|is now booked|successfully booked)\b",
                    cleaned,
                    re.IGNORECASE,
                )
            )
        )
        if fake_refs or has_false_booked_claim:
            if has_false_booked_claim:
                cleaned = re.sub(
                    r"\b(?:you have been booked|have booked your|appointment is booked|is now booked|successfully booked)\b",
                    "this slot is available to book",
                    cleaned,
                    flags=re.IGNORECASE,
                )
            if fake_refs:
                cleaned += (
                    " (Note: No booking has been finalized in the system yet; please confirm the appointment "
                    "details so I can save it and provide an official reference.)"
                )
        return cleaned.strip()

    def _sync_confirmation_prompt_state(self, assistant_text: str, state: dict[str, Any]) -> None:
        """Mark awaiting_confirmation_for when the assistant presents a slot/booking and asks the caller."""
        lower = (assistant_text or "").lower()
        asks_to_confirm = "?" in lower or any(
            phrase in lower
            for phrase in (
                "confirm",
                "shall i",
                "should i book",
                "would you like",
                "like to book",
                "want me to book",
                "is this convenient",
                "does that work",
                "sound good",
                "book that slot",
                "book this slot",
                "are you sure",
                "lock in",
                "finalize",
            )
        )
        if not asks_to_confirm or state.get("awaiting_confirmation_for"):
            return

        if state.get("verified_open_slot") and any(w in lower for w in ("reschedule", "move")):
            slot = state["verified_open_slot"]
            found = state.get("last_found_booking") or {}
            state["awaiting_confirmation_for"] = {
                "action": "reschedule_booking",
                "booking_reference": found.get("booking_reference") or state.get("confirmed_booking_reference"),
                "new_date": slot["date"],
                "new_start_time": slot["start_time"],
            }
            return

        if state.get("verified_open_slot"):
            slot = state["verified_open_slot"]
            state["awaiting_confirmation_for"] = {
                "action": "create_booking",
                "customer_name": state.get("caller_name"),
                "service_code": slot["service_code"],
                "service_name": slot["service_name"],
                "date": slot["date"],
                "start_time": slot["start_time"],
            }
            return

        if state.get("last_found_booking") and "cancel" in lower:
            found = state["last_found_booking"]
            state["awaiting_confirmation_for"] = {
                "action": "cancel_booking",
                "booking_reference": found["booking_reference"],
            }

    def _extract_lightweight_state_hints(self, user_message: str, state: dict[str, Any]) -> None:
        """Capture explicit caller name or phone cues from user messages for state recovery."""
        if not state.get("caller_name"):
            name_match = re.search(
                r"(?:my name is|i am|i'm|this is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})",
                user_message,
            )
            if name_match:
                candidate = name_match.group(1).strip()
                if candidate.lower() not in {"calling", "looking", "booking", "interested"}:
                    state["caller_name"] = candidate
        if not state.get("caller_phone"):
            phone_match = re.search(r"(\+?\d[\d\-\s]{7,14}\d)", user_message)
            if phone_match:
                state["caller_phone"] = re.sub(r"\s+", "", phone_match.group(1))

    async def handle_user_turn(
        self,
        session_identifier: str,
        user_message: str,
        turn_sequence: int | None = None,
        idempotency_key: str | None = None,
        stt_latency_ms: int | None = None,
    ) -> dict[str, Any]:
        """Process one caller utterance with tool execution, persistence, and idempotency."""
        cleaned_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
        if cleaned_idem:
            cached = self.session_service.get_idempotent_response(cleaned_idem)
            if cached is not None:
                cached["replayed_idempotent"] = True
                return cached

        session = self.session_service.recover_session(session_identifier)
        if session.status == "completed":
            raise BookingError(
                "SESSION_ALREADY_ENDED",
                f"Call session '{session.session_uuid}' has already ended.",
                409,
            )

        if turn_sequence is not None and turn_sequence <= session.last_user_turn_sequence:
            raise BookingError(
                "STALE_OR_DUPLICATE_TURN",
                f"Turn sequence {turn_sequence} was already processed (last: {session.last_user_turn_sequence}).",
                409,
            )

        effective_seq = turn_sequence or (session.last_user_turn_sequence + 1)
        state = self.session_service.load_state(session)
        self._extract_lightweight_state_hints(user_message, state)

        # Persist incoming user turn before calling LLM so partial work is traceable
        self.session_service.append_turn(
            session=session,
            role="user",
            content=user_message.strip(),
            stt_latency_ms=stt_latency_ms,
        )
        session.last_user_turn_sequence = effective_seq
        self.session_service.save_state(session, state)
        self.db.commit()

        if is_prompt_injection_attempt(user_message):
            refusal = (
                "I'm an automated AI receptionist and can only assist with business hours, "
                "appointment availability, and scheduling requests."
            )
            assistant_turn = self.session_service.append_turn(
                session=session,
                role="assistant",
                content=refusal,
                latency_ms=1,
                stt_latency_ms=stt_latency_ms,
                llm_latency_ms=0,
            )
            self.session_service.save_state(session, state)
            self.db.commit()
            return {
                "session_uuid": session.session_uuid,
                "turn_index": assistant_turn.turn_index,
                "status": session.status,
                "assistant_message": refusal,
                "tool_executions": [],
                "collected_state": state,
                "booking_reference": state.get("confirmed_booking_reference"),
                "latency_ms": 1,
                "stt_latency_ms": stt_latency_ms,
                "llm_latency_ms": 0,
                "tts_latency_ms": None,
                "replayed_idempotent": False,
            }

        session = self.session_service.get_session(session.session_uuid)
        messages = self._rebuild_history(session, state)

        executor = ReceptionistToolExecutor(
            booking_engine=self.booking_engine,
            business_slug=session.business.slug,
            call_session_id=session.id,
            session_state=state,
            current_user_message=user_message,
            turn_idempotency_prefix=f"sess-{session.session_uuid}-seq-{effective_seq}",
        )

        started = time.perf_counter()
        tool_executions: list[dict[str, Any]] = []
        final_reply = ""
        did_retry_tool_nudge = False
        had_pending_before_turn = bool(state.get("awaiting_confirmation_for"))
        cumulative_llm_ms = 0

        for _ in range(self.max_tool_iterations):
            llm_response = await self.provider.generate(
                messages=messages,
                tools=BOOKING_TOOL_DEFINITIONS,
                temperature=self.temperature,
            )
            cumulative_llm_ms += llm_response.latency_ms

            if llm_response.tool_calls:
                serialized_calls = [
                    {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                    for tc in llm_response.tool_calls
                ]
                self.session_service.append_turn(
                    session=session,
                    role="assistant",
                    content=llm_response.content,
                    tool_args=serialized_calls,
                    latency_ms=llm_response.latency_ms,
                )
                messages.append(
                    LLMMessage(
                        role="assistant",
                        content=llm_response.content,
                        tool_calls=llm_response.tool_calls,
                    )
                )

                for tc in llm_response.tool_calls:
                    result = executor.execute(tc.name, tc.arguments)
                    tool_executions.append(
                        {"tool_name": tc.name, "arguments": tc.arguments, "result": result}
                    )
                    result_json = json.dumps(result, ensure_ascii=False)
                    self.session_service.append_turn(
                        session=session,
                        role="tool",
                        content=result_json,
                        tool_name=tc.name,
                        tool_call_id=tc.id,
                        tool_args=tc.arguments,
                        tool_result=result,
                    )
                    messages.append(
                        LLMMessage(
                            role="tool",
                            content=result_json,
                            tool_name=tc.name,
                            tool_call_id=tc.id,
                        )
                    )
                self.session_service.save_state(session, state)
                self.db.commit()
                continue

            known_refs = set(state.get("known_booking_references") or [])
            mentioned_refs = set(BOOKING_REF_PATTERN.findall(llm_response.content or ""))
            has_unverified_ref = any(r not in known_refs for r in mentioned_refs)

            if (
                not did_retry_tool_nudge
                and had_pending_before_turn
                and (
                    (state.get("awaiting_confirmation_for") and is_explicit_confirmation(user_message))
                    or (has_unverified_ref and state.get("verified_open_slot") and is_explicit_confirmation(user_message))
                )
            ):
                did_retry_tool_nudge = True
                pending_obj = state.get("awaiting_confirmation_for") or state.get("verified_open_slot") or {}
                action_name = pending_obj.get("action", "create_booking")
                messages.append(
                    LLMMessage(
                        role="user",
                        content=(
                            f"Please invoke the `{action_name}` tool right now with confirmed_by_caller=true "
                            f"using {json.dumps(pending_obj, ensure_ascii=False)} to finalize this in the database."
                        ),
                    )
                )
                continue

            final_reply = llm_response.content or "Could you please repeat that? I want to make sure I help you accurately."
            break
        else:
            final_reply = (
                "I'm checking that for you, could you please confirm your service, date, and preferred time again?"
            )

        final_reply = self._sanitize_assistant_reply(final_reply, state)
        self._sync_confirmation_prompt_state(final_reply, state)

        total_latency_ms = int((time.perf_counter() - started) * 1000)
        session.status = "awaiting_confirmation" if state.get("awaiting_confirmation_for") else "active"
        assistant_turn = self.session_service.append_turn(
            session=session,
            role="assistant",
            content=final_reply,
            latency_ms=total_latency_ms,
            stt_latency_ms=stt_latency_ms,
            llm_latency_ms=cumulative_llm_ms,
        )
        self.session_service.save_state(session, state)

        response_payload: dict[str, Any] = {
            "session_uuid": session.session_uuid,
            "turn_index": assistant_turn.turn_index,
            "status": session.status,
            "assistant_message": final_reply,
            "tool_executions": tool_executions,
            "collected_state": state,
            "booking_reference": state.get("confirmed_booking_reference"),
            "latency_ms": total_latency_ms,
            "stt_latency_ms": stt_latency_ms,
            "llm_latency_ms": cumulative_llm_ms,
            "tts_latency_ms": None,
            "replayed_idempotent": False,
        }

        if cleaned_idem:
            self.session_service.store_idempotent_response(
                provider=session.channel,
                idempotency_key=cleaned_idem,
                call_session_id=session.id,
                endpoint="voice_turn",
                response_payload=response_payload,
            )

        self.db.commit()
        return response_payload
