"""Authentication, rate limiting, and public tunnel exposure security helpers."""

from collections import defaultdict, deque
import secrets
import threading
import time

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyHeader

from app.config import Settings, get_settings

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

PUBLIC_TWILIO_WEBHOOK_PATHS = frozenset(
    {
        "/api/v1/twilio/voice/inbound",
        "/api/v1/twilio/voice/gather",
        "/api/v1/twilio/voice/silence",
        "/api/v1/twilio/voice/status",
    }
)


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-key sliding window rate limiter."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check_and_consume(self, key: str, max_requests: int) -> bool:
        """Return True if within limit, recording the hit; False when rate limit exceeded."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= max_requests:
                return False
            bucket.append(now)
            return True


def require_admin_access(
    provided_key: str | None = Security(api_key_header),
    settings: Settings = Depends(get_settings),
) -> None:
    """Enforce constant-time API-key authentication and fail closed when unconfigured."""
    configured_key = settings.admin_api_key.strip()
    is_prod = settings.app_env.strip().lower() == "production"

    # Explicitly opted-out local development without an API key configured
    if not settings.require_admin_auth and not configured_key and not is_prod:
        return

    if not configured_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Administrative authentication is not configured.",
        )

    if not provided_key or not secrets.compare_digest(provided_key.strip(), configured_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header.",
        )


def client_ip_for_request(request: Request) -> str:
    """Extract client address safely for rate limiting."""
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def enforce_rate_limit(
    request: Request,
    bucket: str,
    max_per_minute: int,
    extra_key: str = "",
) -> None:
    """Enforce sliding-window rate limit using app-scoped limiter instance."""
    limiter: SlidingWindowRateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        limiter = SlidingWindowRateLimiter()
        request.app.state.rate_limiter = limiter

    key = f"{bucket}:{client_ip_for_request(request)}:{extra_key}"
    if not limiter.check_and_consume(key, max_requests=max_per_minute):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait briefly before retrying.",
            headers={"Retry-After": "60"},
        )


def _extract_hostname(header_val: str | None) -> str:
    if not header_val:
        return ""
    first = header_val.split(",")[0].strip().lower()
    if ":" in first and not first.startswith("["):
        first = first.split(":", 1)[0]
    return first


def is_public_tunnel_request(request: Request, settings: Settings) -> bool:
    """Detect traffic entering via ngrok or configured public HTTPS webhook host."""
    forwarded_host = _extract_hostname(request.headers.get("x-forwarded-host"))
    host_header = _extract_hostname(request.headers.get("host"))
    public_host = settings.public_base_host()

    for candidate in (forwarded_host, host_header):
        if not candidate:
            continue
        if ".ngrok" in candidate:
            return True
        if public_host and candidate == public_host and candidate not in {"127.0.0.1", "localhost", "testserver"}:
            return True
    return False
