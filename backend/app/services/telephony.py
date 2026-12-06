"""Twilio Programmable Voice TwiML builders, signature validator, and restricted test call service."""

from dataclasses import dataclass
import hashlib
import hmac
import logging
import re
import secrets
import time
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session
from twilio.base.exceptions import TwilioRestException
from twilio.request_validator import RequestValidator
from twilio.rest import Client as TwilioRestClient
from twilio.twiml.voice_response import Gather, VoiceResponse

from app.config import Settings, normalize_e164_phone
from app.services.booking import BookingError
from app.services.call_session import CallSessionService

logger = logging.getLogger(__name__)
OUTBOUND_TOKEN_TTL_SECONDS = 900


def _mask_sid(call_sid: str) -> str:
    cleaned = (call_sid or "").strip()
    if len(cleaned) <= 8:
        return "***"
    return f"{cleaned[:2]}...{cleaned[-6:]}"

GOODBYE_PATTERNS = (
    r"\bgoodbye\b",
    r"\bbye\b",
    r"\bthat'?s all\b",
    r"\bno thank you\b",
    r"\bnothing else\b",
    r"\bthank you,? bye\b",
)

ASSISTANT_FAREWELL_PATTERNS = (
    r"\bgoodbye\b",
    r"\bhave a great day\b",
    r"\bthank you for calling\b",
    r"\bfeel free to call back\b",
)


@dataclass(frozen=True)
class TelephonyStatus:
    """Reports Twilio readiness and India trial compliance notes."""

    enabled: bool
    provider: str
    validate_signature: bool
    voice_language: str
    tts_voice: str
    record_calls_by_default: bool
    public_base_url_configured: bool
    outbound_test_enabled: bool
    authorized_test_numbers_count: int
    note: str


def get_telephony_status(settings: Settings) -> TelephonyStatus:
    """Return read-only telephony readiness snapshot without enabling paid services."""
    configured = bool(settings.twilio_account_sid.strip() and settings.twilio_auth_token.strip())
    return TelephonyStatus(
        enabled=configured,
        provider="twilio_programmable_voice",
        validate_signature=settings.twilio_validate_signature,
        voice_language=settings.twilio_voice_language,
        tts_voice=settings.twilio_tts_voice,
        record_calls_by_default=settings.record_calls_by_default,
        public_base_url_configured=bool(settings.public_base_url.strip()),
        outbound_test_enabled=settings.twilio_allow_outbound_test_calls,
        authorized_test_numbers_count=len(settings.authorized_test_numbers_set()),
        note=(
            "Twilio Free Trial accounts in India can only call/receive with verified caller IDs "
            "(max 5), include a trial banner, cap calls at 10 minutes, and cannot provision Indian (+91) "
            "numbers without a KYC-verified upgraded account."
        ),
    )


def is_goodbye_utterance(text: str) -> bool:
    """Detect whether the caller indicated they are ending the conversation."""
    cleaned = (text or "").strip().lower()
    return any(re.search(pattern, cleaned) for pattern in GOODBYE_PATTERNS)


def assistant_ended_call(reply_text: str, booking_reference: str | None) -> bool:
    """End telephone call gracefully after a completed booking farewell."""
    if not booking_reference:
        return False
    lower = (reply_text or "").lower()
    return any(re.search(pattern, lower) for pattern in ASSISTANT_FAREWELL_PATTERNS)


class TwilioTelephonyService:
    """Handles Twilio webhook authentication, TwiML generation, and restricted test calls."""

    @staticmethod
    def resolve_validation_url(request: Request, settings: Settings) -> str:
        """Compute canonical HTTPS webhook URL matching what Twilio signed."""
        public_base = settings.public_base_url.strip().rstrip("/")
        if public_base:
            query = f"?{request.url.query}" if request.url.query else ""
            return f"{public_base}{request.url.path}{query}"

        url = str(request.url)
        forwarded_proto = request.headers.get("x-forwarded-proto", "").strip().lower()
        forwarded_host = request.headers.get("x-forwarded-host", "").strip()
        if forwarded_host:
            scheme = forwarded_proto or request.url.scheme
            query = f"?{request.url.query}" if request.url.query else ""
            return f"{scheme}://{forwarded_host}{request.url.path}{query}"
        if "ngrok" in url and url.startswith("http://"):
            return url.replace("http://", "https://", 1)
        return url

    @staticmethod
    def create_outbound_webhook_token(
        business_slug: str,
        settings: Settings,
        ttl_seconds: int = OUTBOUND_TOKEN_TTL_SECONDS,
    ) -> tuple[str, str]:
        """Create a short-lived HMAC-SHA256 webhook capability token bound to TWILIO_AUTH_TOKEN."""
        auth_token = settings.twilio_auth_token.strip()
        slug = (business_slug or settings.default_business_slug).strip().lower()
        exp = int(time.time()) + ttl_seconds
        nonce = secrets.token_hex(12)
        payload = f"{slug}:{exp}:{nonce}".encode("utf-8")
        mac = hmac.new(auth_token.encode("utf-8"), payload, hashlib.sha256).hexdigest()[:32]
        return nonce, f"{exp}.{nonce}.{mac}"

    @staticmethod
    def _verify_outbound_webhook_token(
        request: Request,
        form_params: dict[str, Any],
        settings: Settings,
        db: Session | None,
    ) -> bool:
        """Verify HMAC-SHA256 outbound token + AccountSid + active SQLite CallSession nonce."""
        auth_token = settings.twilio_auth_token.strip()
        expected_account_sid = settings.twilio_account_sid.strip()
        vftok = str(request.query_params.get("vftok") or "").strip()
        if not (auth_token and expected_account_sid and vftok and db is not None):
            return False

        parts = vftok.split(".")
        if len(parts) != 3:
            return False
        exp_str, nonce, provided_mac = parts
        if not (exp_str.isdigit() and nonce and provided_mac):
            return False
        if int(exp_str) < int(time.time()):
            return False

        req_slug = (request.query_params.get("business_slug") or settings.default_business_slug).strip().lower()
        payload = f"{req_slug}:{exp_str}:{nonce}".encode("utf-8")
        expected_mac = hmac.new(auth_token.encode("utf-8"), payload, hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(provided_mac, expected_mac):
            return False

        req_account_sid = str(form_params.get("AccountSid") or "").strip()
        if not req_account_sid or not hmac.compare_digest(req_account_sid, expected_account_sid):
            return False

        call_sid = str(form_params.get("CallSid") or "").strip()
        if not call_sid:
            return False

        session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
        auth_record = session_svc.get_idempotent_response(f"twilio:outbound_auth:{call_sid}")
        if not auth_record:
            return False

        stored_nonce = str(auth_record.get("nonce") or "")
        stored_slug = str(auth_record.get("business_slug") or "").strip().lower()
        if not (stored_nonce and hmac.compare_digest(stored_nonce, nonce) and stored_slug == req_slug):
            return False

        try:
            session = session_svc.get_session(call_sid)
        except BookingError:
            return False
        if session.channel != "twilio_voice" or session.status in {"completed", "disconnected"}:
            return False

        return True

    @classmethod
    def validate_signature(
        cls,
        request: Request,
        form_params: dict[str, Any],
        settings: Settings,
        db: Session | None = None,
    ) -> None:
        """Verify X-Twilio-Signature or an active server-issued outbound HMAC call token."""
        if not settings.twilio_validate_signature:
            return

        auth_token = settings.twilio_auth_token.strip()
        if not auth_token:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="TWILIO_AUTH_TOKEN is not configured; cannot verify Twilio webhook signature.",
            )

        signature = request.headers.get("X-Twilio-Signature") or request.headers.get("x-twilio-signature")
        if signature:
            validation_url = cls.resolve_validation_url(request, settings)
            validator = RequestValidator(auth_token)
            str_params = {str(k): str(v) for k, v in form_params.items()}
            if not validator.validate(validation_url, str_params, signature):
                logger.warning("Twilio webhook rejected: invalid X-Twilio-Signature path=%s", request.url.path)
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Invalid Twilio webhook signature.",
                )
            return

        has_vftok = bool(str(request.query_params.get("vftok") or "").strip())
        call_sid_masked = _mask_sid(str(form_params.get("CallSid") or ""))
        if has_vftok and cls._verify_outbound_webhook_token(request, form_params, settings, db):
            logger.info(
                "Twilio webhook authenticated via outbound HMAC call token path=%s call=%s",
                request.url.path,
                call_sid_masked,
            )
            return

        logger.warning(
            "Twilio webhook rejected: missing X-Twilio-Signature has_vftok=%s path=%s call=%s",
            has_vftok,
            request.url.path,
            call_sid_masked,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Invalid or expired Twilio outbound webhook token."
                if has_vftok
                else "Missing X-Twilio-Signature header."
            ),
        )

    @staticmethod
    def build_gather_twiml(
        prompt_text: str,
        action_url: str,
        silence_url: str,
        settings: Settings,
    ) -> str:
        """Build TwiML <Gather input='speech'> with nested <Say> and silence fallback <Redirect>."""
        response = VoiceResponse()
        gather = Gather(
            input="speech",
            action=action_url,
            method="POST",
            language=settings.twilio_voice_language,
            speech_timeout=settings.twilio_gather_speech_timeout,
            timeout=settings.twilio_gather_timeout_seconds,
        )
        gather.say(
            prompt_text,
            voice=settings.twilio_tts_voice,
            language=settings.twilio_voice_language,
        )
        response.append(gather)
        response.redirect(silence_url, method="POST")
        return str(response)

    @staticmethod
    def build_hangup_twiml(closing_text: str, settings: Settings) -> str:
        """Build TwiML speaking a polite closing message and hanging up cleanly."""
        response = VoiceResponse()
        response.say(
            closing_text,
            voice=settings.twilio_tts_voice,
            language=settings.twilio_voice_language,
        )
        response.hangup()
        return str(response)

    @staticmethod
    def place_authorized_test_call(
        to_number: str,
        business_slug: str | None,
        db: Session,
        settings: Settings,
    ) -> dict[str, str]:
        """Initiate an outbound test call ONLY to explicitly authorized verified numbers."""
        if not settings.twilio_allow_outbound_test_calls:
            raise BookingError(
                "OUTBOUND_TEST_DISABLED",
                "Outbound test calls are disabled (set TWILIO_ALLOW_OUTBOUND_TEST_CALLS=true to enable).",
                403,
            )

        cleaned_to = normalize_e164_phone(to_number, default_country_code=settings.default_country_dial_code())
        authorized = settings.authorized_test_numbers_set()
        if not cleaned_to or cleaned_to not in authorized:
            raise BookingError(
                "UNAUTHORIZED_TEST_NUMBER",
                f"Phone number '{to_number.strip()}' is not in TWILIO_AUTHORIZED_TEST_NUMBERS.",
                403,
            )

        sid = settings.twilio_account_sid.strip()
        token = settings.twilio_auth_token.strip()
        from_number = settings.twilio_phone_number.strip()
        public_base = settings.public_base_url.strip().rstrip("/")
        if not (sid and token and from_number and public_base):
            raise BookingError(
                "TWILIO_NOT_CONFIGURED",
                "TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER, and PUBLIC_BASE_URL must be configured.",
                400,
            )

        slug = (business_slug or settings.default_business_slug).strip().lower()
        token_nonce, vftok = TwilioTelephonyService.create_outbound_webhook_token(
            business_slug=slug,
            settings=settings,
        )
        inbound_url = f"{public_base}/api/v1/twilio/voice/inbound?business_slug={slug}&vftok={vftok}"
        status_url = f"{public_base}/api/v1/twilio/voice/status"
        target_url = settings.twilio_twiml_bin_url.strip() or inbound_url

        client = TwilioRestClient(sid, token)
        call = None
        last_exc: TwilioRestException | None = None

        # Trial accounts restrict optional Calls.json params (e.g., record, status_callback_event, or custom URLs).
        # Step through progressively leaner officially supported call payloads without duplicating calls.
        session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
        business = session_svc._get_business(slug)
        inline_twiml = TwilioTelephonyService.build_gather_twiml(
            prompt_text=business.greeting_disclosure,
            action_url=f"{public_base}/api/v1/twilio/voice/gather?turn_seq=1&business_slug={slug}&vftok={vftok}",
            silence_url=f"{public_base}/api/v1/twilio/voice/silence?turn_seq=1&business_slug={slug}&vftok={vftok}",
            settings=settings,
        )

        attempts: list[tuple[str, dict[str, Any]]] = [
            (
                "url+status_callback",
                {
                    "to": cleaned_to,
                    "from_": from_number,
                    "url": target_url,
                    "status_callback": status_url,
                },
            ),
            (
                "url_only",
                {
                    "to": cleaned_to,
                    "from_": from_number,
                    "url": target_url,
                },
            ),
            (
                "inline_twiml",
                {
                    "to": cleaned_to,
                    "from_": from_number,
                    "twiml": inline_twiml,
                },
            ),
        ]

        rejected_tiers: list[str] = []
        for tier_name, call_kwargs in attempts:
            try:
                call = client.calls.create(**call_kwargs)
                break
            except TwilioRestException as exc:
                last_exc = exc
                msg_lower = (exc.msg or "").lower()
                is_trial_param_limit = (
                    exc.status == 400
                    and (
                        "limited parameter access" in msg_lower
                        or "disallowed parameters" in msg_lower
                    )
                )
                if is_trial_param_limit:
                    rejected_tiers.append(tier_name)
                    continue
                raise BookingError(
                    f"TWILIO_ERROR_{exc.code}",
                    f"Twilio rejected outbound call (code {exc.code}): {exc.msg}",
                    400,
                ) from exc

        if call is None and last_exc is not None:
            raise BookingError(
                f"TWILIO_ERROR_{last_exc.code}",
                (
                    f"Twilio Free Trial rejected outbound parameters across {rejected_tiers} "
                    f"(code {last_exc.code}): {last_exc.msg}. "
                    "Free alternatives: (1) configure TWILIO_TWIML_BIN_URL with a free Twilio TwiML Bin "
                    "redirecting to your ngrok inbound URL, (2) dial your Twilio trial number inbound if "
                    "provisioned, or (3) use the Free Local Browser Voice Test on /voice-test."
                ),
                400,
            ) from last_exc

        session, _ = session_svc.start_or_resume_session(
            business_slug=slug,
            channel="twilio_voice",
            external_call_sid=call.sid,
            caller_phone=cleaned_to,
            llm_provider=settings.llm_provider,
            llm_model=settings.ollama_model,
        )
        initial_status = str(getattr(call, "status", "queued") or "queued")
        session.last_call_status = initial_status
        session_svc.store_idempotent_response(
            provider="twilio_voice",
            idempotency_key=f"twilio:outbound_auth:{call.sid}",
            call_session_id=session.id,
            endpoint="twilio_outbound_token",
            response_payload={"nonce": token_nonce, "business_slug": slug},
        )
        db.commit()
        return {
            "call_sid": call.sid,
            "to_number": cleaned_to,
            "from_number": from_number,
            "status": initial_status,
            "session_uuid": session.session_uuid,
        }

    @staticmethod
    def hangup_call(call_sid: str, db: Session, settings: Settings) -> dict[str, Any]:
        """Terminate an active/ringing Twilio call and close its persisted CallSession."""
        cleaned_sid = call_sid.strip()
        if not cleaned_sid:
            raise BookingError("INVALID_CALL_SID", "CallSid is required.", 422)

        sid = settings.twilio_account_sid.strip()
        token = settings.twilio_auth_token.strip()
        twilio_status = "completed"
        if sid and token:
            client = TwilioRestClient(sid, token)
            try:
                updated = client.calls(cleaned_sid).update(status="completed")
                twilio_status = str(getattr(updated, "status", "completed") or "completed")
            except TwilioRestException as exc:
                # Queued/ringing outbound calls use status='canceled' in Twilio REST API
                try:
                    updated = client.calls(cleaned_sid).update(status="canceled")
                    twilio_status = str(getattr(updated, "status", "canceled") or "canceled")
                except TwilioRestException:
                    twilio_status = f"ended_local ({exc.code})"

        session_svc = CallSessionService(db, default_business_slug=settings.default_business_slug)
        session = session_svc.end_session(
            cleaned_sid,
            reason="caller_ended",
            last_call_status=twilio_status,
        )
        return {
            "call_sid": cleaned_sid,
            "session_uuid": session.session_uuid,
            "status": session.status,
            "last_call_status": session.last_call_status,
            "duration_seconds": session.duration_seconds,
            "summary": session.summary,
        }
