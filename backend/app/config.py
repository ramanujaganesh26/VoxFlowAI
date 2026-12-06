"""Application settings loaded from environment variables and .env files."""

from functools import lru_cache
from pathlib import Path
import re
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent


def normalize_e164_phone(raw_number: str, default_country_code: str = "+91") -> str:
    """Normalize local/formatted phone numbers into canonical E.164 when unambiguous."""
    cleaned = re.sub(r"[\s\-().\"']", "", (raw_number or "").strip())
    if not cleaned:
        return ""
    if cleaned.startswith("+"):
        return f"+{re.sub(r'\D', '', cleaned[1:])}"
    digits = re.sub(r"\D", "", cleaned)
    if not digits:
        return ""
    if len(digits) == 10:
        cc = default_country_code if default_country_code.startswith("+") else f"+{default_country_code}"
        return f"{cc}{digits}"
    if len(digits) == 12 and digits.startswith("91"):
        return f"+{digits}"
    return f"+{digits}"


class Settings(BaseSettings):
    """Central configuration for VoxFlow AI."""

    app_name: str = "VoxFlow AI"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    # Security & privacy (fail closed by default unless explicitly configured)
    admin_api_key: str = ""
    require_admin_auth: bool = True
    record_calls_by_default: bool = False
    public_webhook_allow_only: bool = True
    allowed_cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_audio_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=50 * 1024 * 1024)
    max_json_body_bytes: int = Field(default=1024 * 1024, ge=1024, le=10 * 1024 * 1024)
    outbound_call_rate_limit_per_minute: int = Field(default=3, ge=1, le=30)
    api_rate_limit_per_minute: int = Field(default=60, ge=5, le=1000)

    # Persistence
    database_url: str = f"sqlite:///{(BACKEND_DIR / 'data' / 'voxflow.db').as_posix()}"

    # Business defaults
    default_business_slug: str = "aarogya-clinic"
    default_timezone: str = "Asia/Kolkata"
    seed_demo_data: bool = True

    # Local Ollama LLM defaults
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_timeout_seconds: float = Field(default=60.0, gt=0.0)
    ollama_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    ollama_num_ctx: int = Field(default=4096, ge=1024, le=32768)
    ollama_num_predict: int = Field(default=220, ge=64, le=2048)
    ollama_keep_alive: str = "30m"

    # Local speech recognition (Faster-Whisper CPU INT8)
    whisper_model_size: str = "base.en"

    # Optional external LLM providers (disabled unless configured)
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-20250514"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # Telephony (Phase 4 - Twilio Programmable Voice)
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""
    twilio_validate_signature: bool = True
    twilio_voice_language: str = "en-IN"
    twilio_tts_voice: str = "Polly.Aditi"
    twilio_gather_speech_timeout: str = "auto"
    twilio_gather_timeout_seconds: int = Field(default=5, ge=2, le=30)
    twilio_max_silence_retries: int = Field(default=2, ge=0, le=5)
    twilio_max_conversation_turns: int = Field(default=16, ge=2, le=40)
    twilio_webhook_llm_timeout_seconds: float = Field(default=11.5, gt=1.0, le=14.0)
    public_base_url: str = ""
    twilio_twiml_bin_url: str = ""
    twilio_allow_outbound_test_calls: bool = False
    twilio_authorized_test_numbers: str = ""

    def default_country_dial_code(self) -> str:
        """Return default dial prefix matching configured region."""
        return "+91" if (self.default_timezone == "Asia/Kolkata" or self.twilio_voice_language.endswith("-IN")) else "+1"

    def authorized_test_numbers_set(self) -> set[str]:
        """Parse and normalize comma-separated authorized E.164 test numbers."""
        cc = self.default_country_dial_code()
        normalized: set[str] = set()
        for num in self.twilio_authorized_test_numbers.split(","):
            val = normalize_e164_phone(num, default_country_code=cc)
            if val:
                normalized.add(val)
        return normalized

    def cors_origins_list(self) -> list[str]:
        """Parse explicit CORS allowlist origins."""
        origins: list[str] = []
        for raw in self.allowed_cors_origins.split(","):
            val = raw.strip().rstrip("/")
            if val and val != "*":
                origins.append(val)
        return origins

    def public_base_host(self) -> str:
        """Return lowercase hostname from PUBLIC_BASE_URL if configured."""
        raw = self.public_base_url.strip()
        if not raw:
            return ""
        parsed = urlparse(raw)
        return (parsed.hostname or "").strip().lower()

    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("default_timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        """Verify that the configured timezone identifier is valid."""
        ZoneInfo(value)
        return value

    @field_validator("ollama_base_url")
    @classmethod
    def validate_ollama_url(cls, value: str) -> str:
        """Restrict Ollama base URL strictly to HTTP/HTTPS with explicit hostname (anti-SSRF)."""
        parsed = urlparse((value or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("OLLAMA_BASE_URL must be an http:// or https:// URL with a valid host.")
        return value.strip().rstrip("/")

    @field_validator("public_base_url")
    @classmethod
    def validate_public_base_url(cls, value: str) -> str:
        """Validate optional PUBLIC_BASE_URL format without enabling open schemes."""
        cleaned = (value or "").strip().rstrip("/")
        if not cleaned:
            return ""
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("PUBLIC_BASE_URL must be empty or a valid https:// URL.")
        return cleaned


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
