"""AI tool definitions and deterministic backend execution with confirmation gating."""

import re
from typing import Any

from app.providers.base import LLMToolDefinition
from app.services.booking import BookingEngine, BookingError

PERMITTED_TOOLS = frozenset(
    {
        "get_business_hours",
        "check_availability",
        "create_booking",
        "find_booking",
        "reschedule_booking",
        "cancel_booking",
    }
)
BOOKING_REF_STRICT_RE = re.compile(r"^VF-\d{8}-[A-Z0-9]{4}$")


def _clean_arg_str(value: Any, field_name: str, max_len: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if "\x00" in text or "<script" in text.lower():
        raise BookingError("INVALID_TOOL_ARGUMENT", f"Rejected unsafe characters in '{field_name}'.", 422)
    if len(text) > max_len:
        raise BookingError("INVALID_TOOL_ARGUMENT", f"Field '{field_name}' exceeds maximum length ({max_len}).", 422)
    return text


def _mask_phone(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 4:
        return "***"
    return f"***{digits[-4:]}"

BOOKING_TOOL_DEFINITIONS: list[LLMToolDefinition] = [
    LLMToolDefinition(
        name="get_business_hours",
        description="Get the business operating hours, timezone, break windows, and active services.",
        parameters={
            "type": "object",
            "properties": {
                "target_date": {
                    "type": "string",
                    "description": "Optional specific date in YYYY-MM-DD format to check open/closed hours.",
                },
            },
            "required": [],
        },
    ),
    LLMToolDefinition(
        name="check_availability",
        description=(
            "Check real database availability for a service on a YYYY-MM-DD date and optional preferred time. "
            "Returns whether the slot is open plus genuine alternative slots if unavailable."
        ),
        parameters={
            "type": "object",
            "properties": {
                "service": {
                    "type": "string",
                    "description": "Service name or code, e.g. 'General Consultation' or 'general-consultation'.",
                },
                "date": {
                    "type": "string",
                    "description": "Appointment date in strict YYYY-MM-DD format.",
                },
                "preferred_time": {
                    "type": "string",
                    "description": "Optional preferred start time in HH:MM (24h) or HH:MM AM/PM format.",
                },
            },
            "required": ["service", "date"],
        },
    ),
    LLMToolDefinition(
        name="create_booking",
        description=(
            "Save a confirmed appointment to the database and generate a unique booking reference. "
            "ONLY call with confirmed_by_caller=true AFTER repeating all details and receiving explicit caller confirmation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "customer_name": {"type": "string", "description": "Caller's full name."},
                "customer_phone": {"type": "string", "description": "Optional caller phone number."},
                "service": {"type": "string", "description": "Service name or code."},
                "date": {"type": "string", "description": "Appointment date in YYYY-MM-DD format."},
                "start_time": {"type": "string", "description": "Start time in HH:MM or HH:MM AM/PM format."},
                "confirmed_by_caller": {
                    "type": "boolean",
                    "description": "Must be true ONLY after caller explicitly confirms the repeated summary.",
                },
                "notes": {"type": "string", "description": "Optional administrative notes."},
            },
            "required": ["customer_name", "service", "date", "start_time", "confirmed_by_caller"],
        },
    ),
    LLMToolDefinition(
        name="find_booking",
        description="Look up existing appointments in the database by booking reference, caller name, phone, or date.",
        parameters={
            "type": "object",
            "properties": {
                "booking_reference": {"type": "string", "description": "Booking reference like VF-20261210-ABCD."},
                "customer_name": {"type": "string", "description": "Caller name to search."},
                "customer_phone": {"type": "string", "description": "Caller phone number."},
                "date": {"type": "string", "description": "Optional date in YYYY-MM-DD format."},
            },
            "required": [],
        },
    ),
    LLMToolDefinition(
        name="reschedule_booking",
        description=(
            "Reschedule an existing appointment to a new verified date and time. "
            "ONLY call with confirmed_by_caller=true AFTER caller explicitly confirms the new slot."
        ),
        parameters={
            "type": "object",
            "properties": {
                "booking_reference": {"type": "string", "description": "Existing booking reference."},
                "new_date": {"type": "string", "description": "New date in YYYY-MM-DD format."},
                "new_start_time": {"type": "string", "description": "New start time in HH:MM or HH:MM AM/PM format."},
                "confirmed_by_caller": {
                    "type": "boolean",
                    "description": "Must be true ONLY after explicit caller confirmation.",
                },
                "reason": {"type": "string", "description": "Optional reason for rescheduling."},
            },
            "required": ["booking_reference", "new_date", "new_start_time", "confirmed_by_caller"],
        },
    ),
    LLMToolDefinition(
        name="cancel_booking",
        description=(
            "Cancel an existing appointment in the database. "
            "ONLY call with confirmed_by_caller=true AFTER caller explicitly confirms the cancellation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "booking_reference": {"type": "string", "description": "Booking reference to cancel."},
                "confirmed_by_caller": {
                    "type": "boolean",
                    "description": "Must be true ONLY after explicit caller confirmation.",
                },
                "reason": {"type": "string", "description": "Optional cancellation reason."},
            },
            "required": ["booking_reference", "confirmed_by_caller"],
        },
    ),
]

AFFIRMATIVE_PATTERNS = (
    r"\byes\b",
    r"\byeah\b",
    r"\byep\b",
    r"\bsure\b",
    r"\bconfirm\b",
    r"\bconfirmed\b",
    r"\bgo ahead\b",
    r"\bbook it\b",
    r"\block it\b",
    r"\bsounds good\b",
    r"\bthat works\b",
    r"\bcorrect\b",
    r"\bokay\b",
    r"\bok\b",
    r"\bproceed\b",
    r"\bdo it\b",
)

REJECTION_OR_CHANGE_PATTERNS = (
    r"\bno\b",
    r"\bnope\b",
    r"\bdon'?t\b",
    r"\bdo not\b",
    r"\bnot yet\b",
    r"\bwait\b",
    r"\bhold on\b",
    r"\bnever ?mind\b",
    r"\bchange\b",
    r"\bdifferent\b",
    r"\binstead\b",
)


def is_explicit_confirmation(user_message: str) -> bool:
    """Return True only when user utterance expresses clear affirmative confirmation without negation."""
    text = (user_message or "").strip().lower()
    if not text:
        return False
    if any(re.search(pattern, text) for pattern in REJECTION_OR_CHANGE_PATTERNS):
        return False
    return any(re.search(pattern, text) for pattern in AFFIRMATIVE_PATTERNS)


class ReceptionistToolExecutor:
    """Executes AI tool calls against BookingEngine while enforcing state & confirmation gates."""

    def __init__(
        self,
        booking_engine: BookingEngine,
        business_slug: str,
        call_session_id: int,
        session_state: dict[str, Any],
        current_user_message: str,
        turn_idempotency_prefix: str,
    ) -> None:
        self.engine = booking_engine
        self.business_slug = business_slug
        self.call_session_id = call_session_id
        self.state = session_state
        self.current_user_message = current_user_message
        self.turn_idempotency_prefix = turn_idempotency_prefix

    def _register_reference(self, ref: str) -> None:
        refs = list(self.state.get("known_booking_references") or [])
        if ref not in refs:
            refs.append(ref)
        self.state["known_booking_references"] = refs

    def _caller_matches_booking(self, appt: dict[str, Any], booking_ref: str) -> bool:
        """Require caller identity corroboration before AI can view/modify existing bookings."""
        if self.state.get("confirmed_booking_reference") == booking_ref:
            return True
        caller_name = re.sub(r"\s+", " ", str(self.state.get("caller_name") or "").strip().lower())
        appt_name = re.sub(r"\s+", " ", str(appt.get("customer_name") or "").strip().lower())
        if caller_name and appt_name and (caller_name == appt_name or caller_name in appt_name or appt_name in caller_name):
            return True
        caller_digits = re.sub(r"\D", "", str(self.state.get("caller_phone") or ""))
        appt_digits = re.sub(r"\D", "", str(appt.get("customer_phone") or ""))
        if len(caller_digits) >= 4 and len(appt_digits) >= 4 and caller_digits[-4:] == appt_digits[-4:]:
            return True
        return False

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run an allowlisted tool deterministically after strict argument & identity validation."""
        if tool_name not in PERMITTED_TOOLS:
            return {"ok": False, "error_code": "UNKNOWN_TOOL", "message": f"Tool '{tool_name}' is not permitted."}
        if not isinstance(args, dict):
            return {"ok": False, "error_code": "INVALID_TOOL_ARGUMENT", "message": "Tool arguments must be an object."}

        try:
            if tool_name == "get_business_hours":
                data = self.engine.get_business_hours(
                    business_slug=self.business_slug,
                    target_date=args.get("target_date"),
                )
                return {"ok": True, "data": data}

            if tool_name == "check_availability":
                service = str(args.get("service", "")).strip()
                date_str = str(args.get("date", "")).strip()
                preferred_time = args.get("preferred_time")
                data = self.engine.check_availability(
                    service=service,
                    date_str=date_str,
                    preferred_time=preferred_time,
                    business_slug=self.business_slug,
                )
                self.state["intent"] = self.state.get("intent") or "book"
                self.state["service_code"] = data["service_code"]
                self.state["service_name"] = data["service_name"]
                self.state["preferred_date"] = data["date"]
                if data["requested_time"]:
                    self.state["preferred_time"] = data["requested_time"]
                self.state["last_availability_result"] = {
                    "service_code": data["service_code"],
                    "date": data["date"],
                    "requested_time": data["requested_time"],
                    "is_requested_time_available": data["is_requested_time_available"],
                    "reason": data["reason"],
                }
                if data["is_requested_time_available"]:
                    self.state["verified_open_slot"] = {
                        "service_code": data["service_code"],
                        "service_name": data["service_name"],
                        "date": data["date"],
                        "start_time": data["requested_time"],
                    }
                else:
                    self.state["verified_open_slot"] = None
                    self.state["awaiting_confirmation_for"] = None

                # Keep LLM tool payload concise so the model does not read out 30+ slots in voice replies
                llm_data = dict(data)
                if data.get("is_requested_time_available"):
                    llm_data["available_slots"] = [
                        s for s in data["available_slots"] if s["start_time"] == data["requested_time"]
                    ]
                else:
                    llm_data["available_slots"] = data["available_slots"][:6]
                return {"ok": True, "data": llm_data}

            if tool_name == "create_booking":
                customer_name = _clean_arg_str(args.get("customer_name") or self.state.get("caller_name"), "customer_name", 160)
                service = _clean_arg_str(args.get("service") or self.state.get("service_code"), "service", 100)
                date_str = _clean_arg_str(args.get("date") or self.state.get("preferred_date"), "date", 20)
                start_time = _clean_arg_str(args.get("start_time") or self.state.get("preferred_time"), "start_time", 20)
                notes = _clean_arg_str(args.get("notes"), "notes", 500) or None
                customer_phone = _clean_arg_str(args.get("customer_phone") or self.state.get("caller_phone"), "customer_phone", 32) or None
                confirmed_flag = bool(args.get("confirmed_by_caller", False))

                if customer_name:
                    self.state["caller_name"] = customer_name

                pending = self.state.get("awaiting_confirmation_for")
                user_confirmed_now = is_explicit_confirmation(self.current_user_message)

                # Enforce strict 2-step confirmation:
                # Never save if tool arg is False OR if the assistant never presented a summary on a prior turn
                # OR if the current user utterance did not clearly confirm.
                if not confirmed_flag or not pending or not user_confirmed_now:
                    availability = self.engine.check_availability(
                        service=service,
                        date_str=date_str,
                        preferred_time=start_time,
                        business_slug=self.business_slug,
                    )
                    if availability["is_requested_time_available"]:
                        self.state["service_code"] = availability["service_code"]
                        self.state["service_name"] = availability["service_name"]
                        self.state["preferred_date"] = availability["date"]
                        self.state["preferred_time"] = availability["requested_time"]
                        self.state["verified_open_slot"] = {
                            "service_code": availability["service_code"],
                            "service_name": availability["service_name"],
                            "date": availability["date"],
                            "start_time": availability["requested_time"],
                        }
                        self.state["awaiting_confirmation_for"] = {
                            "action": "create_booking",
                            "customer_name": customer_name,
                            "service_code": availability["service_code"],
                            "service_name": availability["service_name"],
                            "date": availability["date"],
                            "start_time": availability["requested_time"],
                        }
                        return {
                            "ok": False,
                            "error_code": "CALLER_CONFIRMATION_REQUIRED",
                            "slot_available": True,
                            "message": (
                                "Booking was NOT created yet because the caller has not explicitly confirmed "
                                "after hearing the full appointment summary. Repeat the caller name, service, "
                                "date, and time clearly and ask the caller to explicitly confirm."
                            ),
                        }
                    return {
                        "ok": False,
                        "error_code": "SLOT_UNAVAILABLE",
                        "message": f"Requested slot is unavailable ({availability['reason']}).",
                        "alternatives": availability["next_available_slots"],
                    }

                appt, replayed = self.engine.create_booking(
                    customer_name=customer_name,
                    service=service,
                    date_str=date_str,
                    start_time_str=start_time,
                    confirmed_by_caller=True,
                    customer_phone=customer_phone,
                    notes=notes,
                    idempotency_key=f"{self.turn_idempotency_prefix}-create",
                    business_slug=self.business_slug,
                    call_session_id=self.call_session_id,
                )
                self.state["confirmed_booking_reference"] = appt["booking_reference"]
                self.state["awaiting_confirmation_for"] = None
                self.state["verified_open_slot"] = None
                self._register_reference(appt["booking_reference"])
                return {"ok": True, "replayed": replayed, "data": appt}

            if tool_name == "find_booking":
                ref_q = _clean_arg_str(args.get("booking_reference"), "booking_reference", 32).upper()
                name_q = _clean_arg_str(args.get("customer_name"), "customer_name", 160)
                phone_q = _clean_arg_str(args.get("customer_phone"), "customer_phone", 32)
                date_q = _clean_arg_str(args.get("date"), "date", 20)

                # Disallow unbounded wildcard customer-list dumping from untrusted voice calls
                if not ref_q and not (name_q and (phone_q or date_q)):
                    return {
                        "ok": False,
                        "error_code": "CALLER_IDENTITY_VERIFICATION_REQUIRED",
                        "message": "Please ask the caller for their booking reference or both their full name and appointment date or phone number.",
                    }
                if name_q and not self.state.get("caller_name"):
                    self.state["caller_name"] = name_q
                if phone_q and not self.state.get("caller_phone"):
                    self.state["caller_phone"] = phone_q

                results = self.engine.find_booking(
                    booking_reference=ref_q or None,
                    customer_name=name_q or None,
                    customer_phone=phone_q or None,
                    date_str=date_q or None,
                    business_slug=self.business_slug,
                )
                sanitized_matches: list[dict[str, Any]] = []
                for item in results:
                    self._register_reference(item["booking_reference"])
                    redacted = dict(item)
                    redacted["customer_phone"] = _mask_phone(item.get("customer_phone"))
                    redacted["notes"] = None
                    sanitized_matches.append(redacted)
                if sanitized_matches:
                    self.state["last_found_booking"] = sanitized_matches[0]
                return {"ok": True, "data": {"matches": sanitized_matches, "count": len(sanitized_matches)}}

            if tool_name == "reschedule_booking":
                ref = _clean_arg_str(args.get("booking_reference"), "booking_reference", 32).upper()
                if not BOOKING_REF_STRICT_RE.fullmatch(ref):
                    return {"ok": False, "error_code": "INVALID_REFERENCE", "message": "Invalid booking reference format."}
                new_date = _clean_arg_str(args.get("new_date"), "new_date", 20)
                new_time = _clean_arg_str(args.get("new_start_time"), "new_start_time", 20)
                reason = _clean_arg_str(args.get("reason"), "reason", 300) or None
                confirmed_flag = bool(args.get("confirmed_by_caller", False))

                existing_list = self.engine.find_booking(
                    booking_reference=ref,
                    business_slug=self.business_slug,
                    include_cancelled=False,
                )
                if not existing_list:
                    return {"ok": False, "error_code": "BOOKING_NOT_FOUND", "message": f"No active booking '{ref}' found for this business."}
                if not self._caller_matches_booking(existing_list[0], ref):
                    return {
                        "ok": False,
                        "error_code": "CALLER_IDENTITY_VERIFICATION_REQUIRED",
                        "message": "Before rescheduling, ask the caller to verify their full name or phone number matching this booking.",
                    }

                pending = self.state.get("awaiting_confirmation_for")
                user_confirmed_now = is_explicit_confirmation(self.current_user_message)

                if not confirmed_flag or not pending or not user_confirmed_now:
                    self.state["awaiting_confirmation_for"] = {
                        "action": "reschedule_booking",
                        "booking_reference": ref,
                        "new_date": new_date,
                        "new_start_time": new_time,
                    }
                    return {
                        "ok": False,
                        "error_code": "CALLER_CONFIRMATION_REQUIRED",
                        "message": (
                            "Reschedule was NOT saved yet. Repeat the booking reference and new date/time "
                            "and ask the caller for explicit confirmation."
                        ),
                    }

                appt = self.engine.reschedule_booking(
                    booking_reference=ref,
                    new_date_str=new_date,
                    new_start_time_str=new_time,
                    confirmed_by_caller=True,
                    reason=reason,
                    idempotency_key=f"{self.turn_idempotency_prefix}-reschedule",
                    business_slug=self.business_slug,
                )
                self.state["awaiting_confirmation_for"] = None
                self.state["confirmed_booking_reference"] = appt["booking_reference"]
                self.state["preferred_date"] = appt["local_date"]
                self.state["preferred_time"] = appt["local_start_time"]
                self._register_reference(appt["booking_reference"])
                return {"ok": True, "data": appt}

            if tool_name == "cancel_booking":
                ref = _clean_arg_str(args.get("booking_reference"), "booking_reference", 32).upper()
                if not BOOKING_REF_STRICT_RE.fullmatch(ref):
                    return {"ok": False, "error_code": "INVALID_REFERENCE", "message": "Invalid booking reference format."}
                reason = _clean_arg_str(args.get("reason"), "reason", 300) or None
                confirmed_flag = bool(args.get("confirmed_by_caller", False))

                existing_list = self.engine.find_booking(
                    booking_reference=ref,
                    business_slug=self.business_slug,
                    include_cancelled=False,
                )
                if not existing_list:
                    return {"ok": False, "error_code": "BOOKING_NOT_FOUND", "message": f"No active booking '{ref}' found for this business."}
                if not self._caller_matches_booking(existing_list[0], ref):
                    return {
                        "ok": False,
                        "error_code": "CALLER_IDENTITY_VERIFICATION_REQUIRED",
                        "message": "Before cancelling, ask the caller to verify their full name or phone number matching this booking.",
                    }

                pending = self.state.get("awaiting_confirmation_for")
                user_confirmed_now = is_explicit_confirmation(self.current_user_message)

                if not confirmed_flag or not pending or not user_confirmed_now:
                    self.state["awaiting_confirmation_for"] = {
                        "action": "cancel_booking",
                        "booking_reference": ref,
                    }
                    return {
                        "ok": False,
                        "error_code": "CALLER_CONFIRMATION_REQUIRED",
                        "message": (
                            "Cancellation was NOT applied yet. Confirm with the caller that they want to "
                            f"cancel booking {ref} before proceeding."
                        ),
                    }

                appt = self.engine.cancel_booking(
                    booking_reference=ref,
                    confirmed_by_caller=True,
                    reason=reason,
                    business_slug=self.business_slug,
                )
                self.state["awaiting_confirmation_for"] = None
                self._register_reference(appt["booking_reference"])
                return {"ok": True, "data": appt}

            return {"ok": False, "error_code": "UNKNOWN_TOOL", "message": f"Unknown tool '{tool_name}'."}

        except BookingError as exc:
            return {"ok": False, "error_code": exc.error_code, "message": exc.message}
