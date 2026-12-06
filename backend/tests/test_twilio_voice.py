"""Automated regression tests for Phase 4 Twilio Programmable Voice webhooks & browser voice endpoints."""

from datetime import date, timedelta
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from app.config import Settings, get_settings
from app.providers.base import (
    LLMMessage,
    LLMProvider,
    LLMResponse,
    LLMToolDefinition,
    ProviderError,
    ToolCallRequest,
)

TEST_AUTH_TOKEN = "test-twilio-auth-token-12345"
TEST_PUBLIC_BASE = "https://voxflow-test.ngrok-free.app"


class SequencedTwilioLLMProvider(LLMProvider):
    """Deterministic multi-turn provider supporting normal flow and simulated Ollama outages."""

    provider_name = "twilio-test-llm"
    model_name = "qwen2.5:7b-test"

    def __init__(self, target_date: str) -> None:
        self.target_date = target_date
        self.fail_next_call = False
        self.generate_count = 0

    async def generate(
        self,
        messages: list[LLMMessage],
        tools: list[LLMToolDefinition] | None = None,
        temperature: float = 0.2,
    ) -> LLMResponse:
        self.generate_count += 1
        if self.fail_next_call:
            self.fail_next_call = False
            raise ProviderError("OLLAMA_UNREACHABLE", "Simulated Ollama daemon timeout")

        last = messages[-1]
        if last.role == "user" and "consultation" in last.content.lower():
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_avail",
                        name="check_availability",
                        arguments={
                            "service": "general-consultation",
                            "date": self.target_date,
                            "preferred_time": "11:00",
                        },
                    )
                ],
                raw_model=self.model_name,
                latency_ms=15,
            )
        if last.role == "tool":
            payload = json.loads(last.content)
            if "booking_reference" in last.content:
                ref = payload["data"]["booking_reference"]
                return LLMResponse(
                    content=(
                        f"Your General Consultation is confirmed with booking reference {ref}. "
                        "Thank you for calling Aarogya Care Clinic. Goodbye!"
                    ),
                    tool_calls=[],
                    raw_model=self.model_name,
                    latency_ms=18,
                )
            return LLMResponse(
                content=(
                    f"11:00 AM on {self.target_date} is available for Priya Kapoor. "
                    "Please confirm if you would like me to book this appointment."
                ),
                tool_calls=[],
                raw_model=self.model_name,
                latency_ms=12,
            )
        if last.role == "user" and "yes" in last.content.lower():
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="tc_book",
                        name="create_booking",
                        arguments={
                            "customer_name": "Priya Kapoor",
                            "service": "general-consultation",
                            "date": self.target_date,
                            "start_time": "11:00",
                            "confirmed_by_caller": True,
                        },
                    )
                ],
                raw_model=self.model_name,
                latency_ms=16,
            )
        return LLMResponse(
            content="Please tell me which service, date, and time you prefer.",
            tool_calls=[],
            raw_model=self.model_name,
            latency_ms=10,
        )

    async def health_check(self) -> dict[str, Any]:
        return {"reachable": True, "model_available": True, "models": [self.model_name]}


def _next_open_weekday(days_ahead: int = 3) -> str:
    target = date.today() + timedelta(days=days_ahead)
    while target.weekday() == 6:
        target += timedelta(days=1)
    return target.isoformat()


def _signed_headers(path_with_query: str, params: dict[str, str], auth_token: str = TEST_AUTH_TOKEN) -> dict[str, str]:
    validator = RequestValidator(auth_token)
    sig = validator.compute_signature(f"{TEST_PUBLIC_BASE}{path_with_query}", params)
    return {"X-Twilio-Signature": sig}


def _configure_twilio_settings(api_client: TestClient, tmp_path: Path, **overrides: Any) -> Any:
    original = api_client.app.dependency_overrides[get_settings]

    def _override() -> Settings:
        base = {
            "database_url": f"sqlite:///{(tmp_path / 'test_voxflow.db').as_posix()}",
            "seed_demo_data": False,
            "default_timezone": "Asia/Kolkata",
            "default_business_slug": "aarogya-clinic",
            "twilio_account_sid": "AC00000000000000000000000000000000",
            "twilio_auth_token": TEST_AUTH_TOKEN,
            "twilio_phone_number": "+15005550006",
            "twilio_validate_signature": True,
            "twilio_max_silence_retries": 1,
            "public_base_url": TEST_PUBLIC_BASE,
            "twilio_allow_outbound_test_calls": False,
            "twilio_authorized_test_numbers": "+919876543210",
            "require_admin_auth": False,
            "admin_api_key": "",
        }
        base.update(overrides)
        return Settings(**base)

    api_client.app.dependency_overrides[get_settings] = _override
    return original


def test_twilio_invalid_signature_rejected(api_client: TestClient, tmp_path: Path) -> None:
    """Missing or tampered X-Twilio-Signature must return HTTP 403 Forbidden."""
    original = _configure_twilio_settings(api_client, tmp_path)
    try:
        missing = api_client.post(
            "/api/v1/twilio/voice/inbound",
            data={"CallSid": "CA-SIG-01", "From": "+919000000001"},
        )
        assert missing.status_code == 403

        invalid = api_client.post(
            "/api/v1/twilio/voice/inbound",
            data={"CallSid": "CA-SIG-01", "From": "+919000000001"},
            headers={"X-Twilio-Signature": "invalid-signature-xyz"},
        )
        assert invalid.status_code == 403
    finally:
        api_client.app.dependency_overrides[get_settings] = original


def test_twilio_inbound_multiturn_booking_duplicate_and_status_callback(
    api_client: TestClient, tmp_path: Path
) -> None:
    """Full Twilio CallSid flow: inbound TwiML, multi-turn Gather, booking confirm, duplicate retry, and status callback."""
    target_date = _next_open_weekday(3)
    provider = SequencedTwilioLLMProvider(target_date)
    original_settings = _configure_twilio_settings(api_client, tmp_path)
    api_client.app.state.llm_provider_override = provider

    try:
        # 1. Inbound call webhook with valid signature
        inbound_params = {"CallSid": "CA-FLOW-100", "From": "+919000000010", "CallStatus": "ringing"}
        inbound = api_client.post(
            "/api/v1/twilio/voice/inbound",
            data=inbound_params,
            headers=_signed_headers("/api/v1/twilio/voice/inbound", inbound_params),
        )
        assert inbound.status_code == 200
        assert "application/xml" in inbound.headers["content-type"]

        root = ET.fromstring(inbound.text)
        assert root.tag == "Response"
        gather = root.find("Gather")
        assert gather is not None
        assert gather.attrib["input"] == "speech"
        assert "turn_seq=1" in gather.attrib["action"]
        say_text = gather.find("Say").text or ""
        assert "automated AI receptionist" in say_text
        assert root.find("Redirect") is not None

        # Duplicate inbound webhook retry replays cached TwiML cleanly
        inbound_dup = api_client.post(
            "/api/v1/twilio/voice/inbound",
            data=inbound_params,
            headers=_signed_headers("/api/v1/twilio/voice/inbound", inbound_params),
        )
        assert inbound_dup.status_code == 200
        assert inbound_dup.text == inbound.text

        # 2. Turn 1 Gather speech -> checks availability and asks confirmation
        g1_path = "/api/v1/twilio/voice/gather?turn_seq=1"
        g1_params = {
            "CallSid": "CA-FLOW-100",
            "SpeechResult": f"Hi, I am Priya Kapoor. I need a General Consultation on {target_date} at 11:00 AM.",
            "Confidence": "0.94",
        }
        g1 = api_client.post(g1_path, data=g1_params, headers=_signed_headers(g1_path, g1_params))
        assert g1.status_code == 200
        g1_root = ET.fromstring(g1.text)
        g1_gather = g1_root.find("Gather")
        assert g1_gather is not None
        assert "turn_seq=2" in g1_gather.attrib["action"]
        assert "confirm" in (g1_gather.find("Say").text or "").lower()

        # Duplicate Turn 1 retry must NOT call LLM again
        calls_before_dup = provider.generate_count
        g1_dup = api_client.post(g1_path, data=g1_params, headers=_signed_headers(g1_path, g1_params))
        assert g1_dup.status_code == 200
        assert g1_dup.text == g1.text
        assert provider.generate_count == calls_before_dup

        # 3. Turn 2 Gather speech ("Yes, confirm") -> saves booking and terminates politely with <Hangup/>
        g2_path = "/api/v1/twilio/voice/gather?turn_seq=2"
        g2_params = {"CallSid": "CA-FLOW-100", "SpeechResult": "Yes, please confirm and book it.", "Confidence": "0.97"}
        g2 = api_client.post(g2_path, data=g2_params, headers=_signed_headers(g2_path, g2_params))
        assert g2.status_code == 200
        g2_root = ET.fromstring(g2.text)
        assert g2_root.find("Hangup") is not None
        g2_say = g2_root.find("Say").text or ""
        assert "VF-" in g2_say

        # Verify real appointment exists in SQLite
        appts = api_client.get("/api/v1/appointments", params={"customer_name": "Priya Kapoor"}).json()
        assert len(appts) == 1
        assert appts[0]["status"] == "confirmed"
        assert appts[0]["booking_reference"] in g2_say

        # 4. Status callback persists duration & terminal call status
        status_params = {"CallSid": "CA-FLOW-100", "CallStatus": "completed", "CallDuration": "48"}
        cb = api_client.post(
            "/api/v1/twilio/voice/status",
            data=status_params,
            headers=_signed_headers("/api/v1/twilio/voice/status", status_params),
        )
        assert cb.status_code == 200
        assert cb.json()["tracked"] is True

        call_detail = api_client.get("/api/v1/calls/CA-FLOW-100").json()
        assert call_detail["is_real_telephone_call"] is True
        assert call_detail["duration_seconds"] == 48
        assert call_detail["last_call_status"] == "completed"
        assert call_detail["status"] == "completed"
    finally:
        api_client.app.state.llm_provider_override = None
        api_client.app.dependency_overrides[get_settings] = original_settings


def test_twilio_empty_speech_silence_retries_and_hangup(
    api_client: TestClient, tmp_path: Path
) -> None:
    """Empty SpeechResult and silence timeouts retry up to max retries then hang up politely."""
    original_settings = _configure_twilio_settings(api_client, tmp_path, twilio_max_silence_retries=1)
    try:
        inbound_params = {"CallSid": "CA-SILENCE-01", "From": "+919000000011"}
        api_client.post(
            "/api/v1/twilio/voice/inbound",
            data=inbound_params,
            headers=_signed_headers("/api/v1/twilio/voice/inbound", inbound_params),
        )

        # First empty SpeechResult -> retry prompt (<Gather>)
        g_empty_path = "/api/v1/twilio/voice/gather?turn_seq=1"
        g_empty_params = {"CallSid": "CA-SILENCE-01", "SpeechResult": "   "}
        r1 = api_client.post(g_empty_path, data=g_empty_params, headers=_signed_headers(g_empty_path, g_empty_params))
        assert r1.status_code == 200
        assert ET.fromstring(r1.text).find("Gather") is not None

        # Second silence exceeds max_silence_retries=1 -> polite <Hangup/> + disconnected
        s_path = "/api/v1/twilio/voice/silence?turn_seq=1"
        s_params = {"CallSid": "CA-SILENCE-01"}
        r2 = api_client.post(s_path, data=s_params, headers=_signed_headers(s_path, s_params))
        assert r2.status_code == 200
        r2_root = ET.fromstring(r2.text)
        assert r2_root.find("Hangup") is not None

        detail = api_client.get("/api/v1/calls/CA-SILENCE-01").json()
        assert detail["status"] == "disconnected"
        assert detail["silence_retry_count"] == 2
    finally:
        api_client.app.dependency_overrides[get_settings] = original_settings


def test_twilio_ollama_failure_recovers_gracefully_without_false_booking(
    api_client: TestClient, tmp_path: Path
) -> None:
    """When Ollama fails mid-call, Twilio webhook returns valid recovery TwiML without announcing a booking."""
    target_date = _next_open_weekday(3)
    provider = SequencedTwilioLLMProvider(target_date)
    original_settings = _configure_twilio_settings(api_client, tmp_path)
    api_client.app.state.llm_provider_override = provider

    try:
        inbound_params = {"CallSid": "CA-OUTAGE-01", "From": "+919000000012"}
        api_client.post(
            "/api/v1/twilio/voice/inbound",
            data=inbound_params,
            headers=_signed_headers("/api/v1/twilio/voice/inbound", inbound_params),
        )

        # Simulate Ollama outage on turn 1
        provider.fail_next_call = True
        g1_path = "/api/v1/twilio/voice/gather?turn_seq=1"
        g1_params = {"CallSid": "CA-OUTAGE-01", "SpeechResult": "Book General Consultation"}
        outage_resp = api_client.post(g1_path, data=g1_params, headers=_signed_headers(g1_path, g1_params))
        assert outage_resp.status_code == 200
        outage_root = ET.fromstring(outage_resp.text)
        gather = outage_root.find("Gather")
        assert gather is not None
        say = (gather.find("Say").text or "").lower()
        assert "no appointment was changed" in say
        assert "vf-" not in say
        assert "turn_seq=2" in gather.attrib["action"]

        # Subsequent retry succeeds once Ollama recovers
        g2_path = "/api/v1/twilio/voice/gather?turn_seq=2"
        g2_params = {
            "CallSid": "CA-OUTAGE-01",
            "SpeechResult": f"Can I check General Consultation on {target_date} at 11:00 AM?",
        }
        ok_resp = api_client.post(g2_path, data=g2_params, headers=_signed_headers(g2_path, g2_params))
        assert ok_resp.status_code == 200
        assert "11:00" in (ET.fromstring(ok_resp.text).find("Gather").find("Say").text or "")
    finally:
        api_client.app.state.llm_provider_override = None
        api_client.app.dependency_overrides[get_settings] = original_settings


def test_twilio_call_disconnection_status_callback(api_client: TestClient, tmp_path: Path) -> None:
    """Call disconnection callback marks active Twilio CallSession as disconnected with summary."""
    original_settings = _configure_twilio_settings(api_client, tmp_path)
    try:
        inbound_params = {"CallSid": "CA-DROP-01", "From": "+919000000013"}
        api_client.post(
            "/api/v1/twilio/voice/inbound",
            data=inbound_params,
            headers=_signed_headers("/api/v1/twilio/voice/inbound", inbound_params),
        )

        drop_params = {"CallSid": "CA-DROP-01", "CallStatus": "no-answer", "CallDuration": "5"}
        cb = api_client.post(
            "/api/v1/twilio/voice/status",
            data=drop_params,
            headers=_signed_headers("/api/v1/twilio/voice/status", drop_params),
        )
        assert cb.status_code == 200
        detail = api_client.get("/api/v1/calls/CA-DROP-01").json()
        assert detail["status"] == "disconnected"
        assert detail["last_call_status"] == "no-answer"
        assert detail["duration_seconds"] == 5
        assert detail["summary"]
    finally:
        api_client.app.dependency_overrides[get_settings] = original_settings


def test_unauthorized_outbound_test_call_rejected_and_authorized_mocked(
    api_client: TestClient, tmp_path: Path
) -> None:
    """Outbound test calls are blocked unless explicitly enabled AND target number is whitelisted."""
    # 1. Disabled by default -> 403
    original_settings = _configure_twilio_settings(api_client, tmp_path, twilio_allow_outbound_test_calls=False)
    try:
        disabled = api_client.post("/api/v1/twilio/voice/outbound-test", json={"to_number": "+919876543210"})
        assert disabled.status_code == 403
        assert disabled.json()["error_code"] == "OUTBOUND_TEST_DISABLED"
    finally:
        api_client.app.dependency_overrides[get_settings] = original_settings

    # 2. Enabled, but unapproved number -> 403
    original_settings = _configure_twilio_settings(
        api_client,
        tmp_path,
        twilio_allow_outbound_test_calls=True,
        twilio_authorized_test_numbers="9876543210",  # 10-digit local Indian entry normalizes to +919876543210
    )
    try:
        unauth = api_client.post("/api/v1/twilio/voice/outbound-test", json={"to_number": "+911111111111"})
        assert unauth.status_code == 403
        assert unauth.json()["error_code"] == "UNAUTHORIZED_TEST_NUMBER"

        # 3. Authorized number -> calls Twilio REST Client cleanly without restricted trial params
        mock_call = MagicMock(sid="CA-OUTBOUND-AUTH-01", status="queued")
        with patch("app.services.telephony.TwilioRestClient") as mock_client_cls:
            mock_client_cls.return_value.calls.create.return_value = mock_call
            ok = api_client.post("/api/v1/twilio/voice/outbound-test", json={"to_number": "+919876543210"})
            assert ok.status_code == 200
            assert ok.json()["call_sid"] == "CA-OUTBOUND-AUTH-01"
            create_kwargs = mock_client_cls.return_value.calls.create.call_args.kwargs
            assert "record" not in create_kwargs
            assert create_kwargs["to"] == "+919876543210"

        # 4. Trial parameter limit on url+status_callback falls back cleanly to url_only / inline_twiml
        from twilio.base.exceptions import TwilioRestException

        mock_fallback_call = MagicMock(sid="CA-OUTBOUND-FALLBACK-02", status="queued")
        with patch("app.services.telephony.TwilioRestClient") as mock_client_cls:
            mock_client_cls.return_value.calls.create.side_effect = [
                TwilioRestException(
                    status=400,
                    uri="/Calls.json",
                    msg="Unable to create record: Invalid or disallowed parameters provided - trial accounts have limited parameter access",
                    code=0,
                ),
                mock_fallback_call,
            ]
            fb = api_client.post("/api/v1/twilio/voice/outbound-test", json={"to_number": "+919876543210"})
            assert fb.status_code == 200
            assert fb.json()["call_sid"] == "CA-OUTBOUND-FALLBACK-02"
            assert mock_client_cls.return_value.calls.create.call_count == 2
    finally:
        api_client.app.dependency_overrides[get_settings] = original_settings


def test_browser_voice_page_and_local_audio_guards(api_client: TestClient) -> None:
    """Browser voice test page loads without Twilio creds and empty audio upload is rejected cleanly."""
    page = api_client.get("/voice-test")
    assert page.status_code == 200
    assert "LOCAL BROWSER VOICE TEST" in page.text
    assert "Not a real PSTN telephone call" in page.text
    assert "Outbound Telephone Call TestBench" in page.text
    assert "Call My Phone" in page.text
    assert "twilioPhoneInput" in page.text

    status_resp = api_client.get("/api/v1/twilio/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["record_calls_by_default"] is False

    empty_audio = api_client.post(
        "/api/v1/voice/transcribe",
        files={"file": ("empty.webm", b"tiny", "audio/webm")},
    )
    assert empty_audio.status_code == 422
    assert empty_audio.json()["error_code"] == "EMPTY_AUDIO"


def test_outbound_call_answered_greeting_live_poll_and_hangup(
    api_client: TestClient, tmp_path: Path
) -> None:
    """Outbound call delivers full greeting on answer, supports live polling, and hangs up cleanly."""
    target_date = _next_open_weekday(3)
    provider = SequencedTwilioLLMProvider(target_date)
    original_settings = _configure_twilio_settings(
        api_client,
        tmp_path,
        twilio_allow_outbound_test_calls=True,
        twilio_authorized_test_numbers="+919876543210",
    )
    api_client.app.state.llm_provider_override = provider

    try:
        mock_call = MagicMock(sid="CA-OUTBOUND-LIVE-01", status="queued")
        mock_updated = MagicMock(sid="CA-OUTBOUND-LIVE-01", status="completed")
        with patch("app.services.telephony.TwilioRestClient") as mock_client_cls:
            mock_client_cls.return_value.calls.create.return_value = mock_call
            mock_client_cls.return_value.calls.return_value.update.return_value = mock_updated

            placed = api_client.post(
                "/api/v1/twilio/voice/outbound-test",
                json={"to_number": "+919876543210", "business_slug": "aarogya-clinic"},
            )
            assert placed.status_code == 200
            assert placed.json()["call_sid"] == "CA-OUTBOUND-LIVE-01"

            # When callee answers, Twilio calls /inbound?business_slug=aarogya-clinic
            inbound_path = "/api/v1/twilio/voice/inbound?business_slug=aarogya-clinic"
            inbound_params = {"CallSid": "CA-OUTBOUND-LIVE-01", "From": "+15005550006", "CallStatus": "in-progress"}
            inbound = api_client.post(
                inbound_path,
                data=inbound_params,
                headers=_signed_headers(inbound_path, inbound_params),
            )
            assert inbound.status_code == 200
            root = ET.fromstring(inbound.text)
            say_text = root.find("Gather").find("Say").text or ""
            # Must speak full clinic AI disclosure greeting, NOT "Welcome back"
            assert "Aarogya Care Clinic" in say_text
            assert "Welcome back" not in say_text

            # Live state poll returns CallSid, status, and transcript
            live = api_client.get("/api/v1/twilio/voice/calls/CA-OUTBOUND-LIVE-01")
            assert live.status_code == 200
            assert live.json()["is_real_telephone_call"] is True
            assert live.json()["last_call_status"] == "in-progress"
            assert len(live.json()["turns"]) >= 1

            # Manual hangup from UI ends Twilio call and SQLite session
            hung = api_client.post("/api/v1/twilio/voice/calls/CA-OUTBOUND-LIVE-01/hangup")
            assert hung.status_code == 200
            assert hung.json()["status"] == "completed"
    finally:
        api_client.app.state.llm_provider_override = None
        api_client.app.dependency_overrides[get_settings] = original_settings


def test_twilio_rest_exception_and_webhook_timeout_handled_cleanly(
    api_client: TestClient, tmp_path: Path
) -> None:
    """Twilio trial rejection returns structured 400 error and slow LLM triggers <15s recovery TwiML."""
    import asyncio
    from twilio.base.exceptions import TwilioRestException

    original_settings = _configure_twilio_settings(
        api_client,
        tmp_path,
        twilio_allow_outbound_test_calls=True,
        twilio_authorized_test_numbers="+919876543210",
        twilio_webhook_llm_timeout_seconds=1.1,
    )
    try:
        with patch("app.services.telephony.TwilioRestClient") as mock_client_cls:
            mock_client_cls.return_value.calls.create.side_effect = TwilioRestException(
                status=400,
                uri="/Calls.json",
                msg="Trial accounts cannot call unverified numbers",
                code=21219,
            )
            err = api_client.post(
                "/api/v1/twilio/voice/outbound-test",
                json={"to_number": "+919876543210"},
            )
            assert err.status_code == 400
            assert err.json()["error_code"] == "TWILIO_ERROR_21219"
            assert "21219" in err.json()["detail"]

        # Test slow LLM hitting webhook timeout guard cleanly
        class SlowLLMProvider(LLMProvider):
            provider_name = "slow-test"
            model_name = "slow"

            async def generate(self, messages, tools=None, temperature=0.2):
                await asyncio.sleep(2.0)
                return LLMResponse(content="Late", tool_calls=[], raw_model="slow", latency_ms=2000)

            async def health_check(self):
                return {"reachable": True, "model_available": True}

        api_client.app.state.llm_provider_override = SlowLLMProvider()
        inbound_params = {"CallSid": "CA-TIMEOUT-01", "From": "+919000000099"}
        api_client.post(
            "/api/v1/twilio/voice/inbound",
            data=inbound_params,
            headers=_signed_headers("/api/v1/twilio/voice/inbound", inbound_params),
        )
        g_path = "/api/v1/twilio/voice/gather?turn_seq=1"
        g_params = {"CallSid": "CA-TIMEOUT-01", "SpeechResult": "Book tomorrow"}
        resp = api_client.post(g_path, data=g_params, headers=_signed_headers(g_path, g_params))
        assert resp.status_code == 200
        assert "no appointment was changed" in (ET.fromstring(resp.text).find("Gather").find("Say").text or "").lower()
    finally:
        api_client.app.state.llm_provider_override = None
        api_client.app.dependency_overrides[get_settings] = original_settings


def test_pyav_wav_decode_and_transcribe_endpoint(api_client: TestClient) -> None:
    """Verify PyAV 19 compatible WAV decoding and /api/v1/voice/transcribe integration."""
    import io
    import wave

    from app.services.speech import _decode_audio_to_16k_mono

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)
    wav_bytes = buf.getvalue()

    mock_seg = MagicMock(text="Book general consultation tomorrow at 11 AM")
    mock_info = MagicMock(language="en", language_probability=0.99)
    mock_model = MagicMock()
    mock_model.transcribe.return_value = ([mock_seg], mock_info)

    with patch("app.services.speech._get_whisper_model", return_value=mock_model):
        resp = api_client.post(
            "/api/v1/voice/transcribe",
            files={"file": ("sample.wav", wav_bytes, "audio/wav")},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["text"] == "Book general consultation tomorrow at 11 AM"
    assert body["language"] == "en"
    assert body["stt_latency_ms"] >= 0
    assert callable(_decode_audio_to_16k_mono)


def test_outbound_call_without_twilio_signature_uses_verified_hmac_token_and_rejects_forgeries(
    api_client: TestClient, tmp_path: Path
) -> None:
    """Reproduce live TwilioProxy/1.1 outbound webhook omitting X-Twilio-Signature cleanly without bypassing auth."""
    from urllib.parse import urlparse

    target_date = _next_open_weekday(3)
    provider = SequencedTwilioLLMProvider(target_date)
    original_settings = _configure_twilio_settings(
        api_client,
        tmp_path,
        twilio_allow_outbound_test_calls=True,
        twilio_authorized_test_numbers="+919876543210",
    )
    api_client.app.state.llm_provider_override = provider

    try:
        mock_call = MagicMock(sid="CA-OUTBOUND-UNSIGNED-01", status="queued")
        with patch("app.services.telephony.TwilioRestClient") as mock_client_cls:
            mock_client_cls.return_value.calls.create.return_value = mock_call
            placed = api_client.post(
                "/api/v1/twilio/voice/outbound-test",
                json={"to_number": "+919876543210", "business_slug": "aarogya-clinic"},
            )
            assert placed.status_code == 200
            outbound_url = mock_client_cls.return_value.calls.create.call_args.kwargs["url"]

        parsed = urlparse(outbound_url)
        inbound_path_with_query = f"{parsed.path}?{parsed.query}"
        assert "vftok=" in parsed.query

        base_params = {
            "AccountSid": "AC00000000000000000000000000000000",
            "CallSid": "CA-OUTBOUND-UNSIGNED-01",
            "From": "+15005550006",
            "To": "+919876543210",
            "Direction": "outbound-api",
            "CallStatus": "in-progress",
        }

        # 1. Spoofed request WITHOUT vftok (even with valid AccountSid + active CallSid + TwilioProxy UA) -> 403
        no_tok = api_client.post(
            "/api/v1/twilio/voice/inbound?business_slug=aarogya-clinic",
            data=base_params,
            headers={"User-Agent": "TwilioProxy/1.1"},
        )
        assert no_tok.status_code == 403

        # 2. Tampered vftok -> 403
        tampered = api_client.post(
            f"{inbound_path_with_query[:-4]}0000",
            data=base_params,
        )
        assert tampered.status_code == 403

        # 3. Wrong AccountSid with real vftok -> 403
        wrong_acct = api_client.post(
            inbound_path_with_query,
            data={**base_params, "AccountSid": "AC99999999999999999999999999999999"},
        )
        assert wrong_acct.status_code == 403

        # 4. Unknown CallSid with real vftok -> 403
        wrong_sid = api_client.post(
            inbound_path_with_query,
            data={**base_params, "CallSid": "CA-NOT-MY-CALL"},
        )
        assert wrong_sid.status_code == 403

        # 5. Valid vftok paired with invalid X-Twilio-Signature MUST still be rejected -> 403
        bad_sig = api_client.post(
            inbound_path_with_query,
            data=base_params,
            headers={"X-Twilio-Signature": "forged-sig=="},
        )
        assert bad_sig.status_code == 403

        # 6. Genuine unsigned Twilio outbound webhook (exact url from calls.create + AccountSid + CallSid) -> 200 OK
        inbound = api_client.post(
            inbound_path_with_query,
            data=base_params,
            headers={"User-Agent": "TwilioProxy/1.1"},
        )
        assert inbound.status_code == 200
        root = ET.fromstring(inbound.text)
        gather = root.find("Gather")
        assert gather is not None
        assert "Aarogya Care Clinic" in (gather.find("Say").text or "")
        gather_url_1 = urlparse(gather.attrib["action"])
        assert "vftok=" in gather_url_1.query

        # 7. Turn 1 /gather WITHOUT X-Twilio-Signature propagates vftok and gets availability reply
        g1 = api_client.post(
            f"{gather_url_1.path}?{gather_url_1.query}",
            data={
                **base_params,
                "SpeechResult": f"Hi, I am Priya Kapoor. Book General Consultation on {target_date} at 11:00 AM.",
            },
        )
        assert g1.status_code == 200
        g1_gather = ET.fromstring(g1.text).find("Gather")
        assert g1_gather is not None
        assert "confirm" in (g1_gather.find("Say").text or "").lower()
        gather_url_2 = urlparse(g1_gather.attrib["action"])

        # 8. Also verify standard X-Twilio-Signature validation works WITH ?vftok=... in query string!
        g2_path_q = f"{gather_url_2.path}?{gather_url_2.query}"
        g2_params = {**base_params, "SpeechResult": "Yes, please book it."}
        g2 = api_client.post(
            g2_path_q,
            data=g2_params,
            headers=_signed_headers(g2_path_q, g2_params),
        )
        assert g2.status_code == 200
        g2_say = ET.fromstring(g2.text).find("Say").text or ""
        assert "VF-" in g2_say

        # Confirm SQLite appointment persisted
        appts = api_client.get("/api/v1/appointments", params={"customer_name": "Priya Kapoor"}).json()
        assert len(appts) == 1
        assert appts[0]["status"] == "confirmed"

        # 9. Replay of vftok AFTER call ended is rejected -> 403
        replay = api_client.post(inbound_path_with_query, data=base_params)
        assert replay.status_code == 403
    finally:
        api_client.app.state.llm_provider_override = None
        api_client.app.dependency_overrides[get_settings] = original_settings
