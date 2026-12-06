"""FastAPI application entrypoint for VoxFlow AI."""

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.database import SessionLocal, engine, init_db
from app.providers import get_llm_provider
from app.providers.base import ProviderError
from app.routes import (
    appointments_router,
    businesses_router,
    calls_router,
    health_router,
    twilio_router,
    voice_router,
)
from app.security import (
    PUBLIC_TWILIO_WEBHOOK_PATHS,
    SlidingWindowRateLimiter,
    is_public_tunnel_request,
)
from app.seed import seed_default_businesses
from app.services.booking import BookingError

STATIC_DIR = Path(__file__).resolve().parent / "static"
FRONTEND_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize SQLite schema and seed synthetic default businesses on startup."""
    settings = get_settings()
    init_db(engine)
    if settings.seed_demo_data:
        with SessionLocal() as db:
            seed_default_businesses(db, default_timezone=settings.default_timezone)
    if settings.llm_provider == "ollama" and settings.seed_demo_data:
        provider = get_llm_provider(settings)
        warmup_fn = getattr(provider, "warmup", None)
        if callable(warmup_fn):
            asyncio.create_task(warmup_fn())
    yield


def _resolve_request_settings(app: FastAPI):
    override = app.dependency_overrides.get(get_settings)
    return override() if callable(override) else get_settings()


def _apply_security_headers(response, path: str) -> None:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=(), payment=(), usb=()"
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif path in {"/", "/voice-test"}:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "object-src 'none'; "
            "frame-ancestors 'none'; "
            "base-uri 'self';"
        )


def create_app() -> FastAPI:
    """Build and configure the FastAPI application instance."""
    settings = get_settings()
    is_prod = settings.app_env.strip().lower() == "production"
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description=(
            "VoxFlow AI conversational voice receptionist, Twilio Programmable Voice integration, "
            "deterministic SQLite booking engine, and React operations dashboard backend."
        ),
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.rate_limiter = SlidingWindowRateLimiter()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list(),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key"],
    )

    @app.middleware("http")
    async def security_and_tunnel_guard(request: Request, call_next):
        req_settings = _resolve_request_settings(app)
        path = request.url.path

        # 1. Restrict public ngrok/proxy tunnel traffic strictly to required Twilio webhooks
        if req_settings.public_webhook_allow_only and is_public_tunnel_request(request, req_settings):
            if request.method != "POST" or path not in PUBLIC_TWILIO_WEBHOOK_PATHS:
                denied = JSONResponse(
                    status_code=403,
                    content={
                        "error_code": "PUBLIC_TUNNEL_RESTRICTED",
                        "detail": "This endpoint is disabled on the public webhook ingress.",
                    },
                )
                _apply_security_headers(denied, path)
                return denied

        # 2. Enforce request payload size ceilings based on Content-Length when provided
        raw_len = request.headers.get("content-length")
        if raw_len and raw_len.isdigit():
            content_len = int(raw_len)
            max_allowed = (
                req_settings.max_audio_upload_bytes
                if path == "/api/v1/voice/transcribe"
                else req_settings.max_json_body_bytes
            )
            if content_len > max_allowed:
                too_large = JSONResponse(
                    status_code=413,
                    content={
                        "error_code": "PAYLOAD_TOO_LARGE",
                        "detail": "Request payload exceeds the maximum allowed size limit.",
                    },
                )
                _apply_security_headers(too_large, path)
                return too_large

        response = await call_next(request)
        _apply_security_headers(response, path)
        return response

    @app.exception_handler(BookingError)
    async def handle_booking_error(_request: Request, exc: BookingError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error_code": exc.error_code, "detail": exc.message},
        )

    @app.exception_handler(ProviderError)
    async def handle_provider_error(_request: Request, exc: ProviderError) -> JSONResponse:
        logger.warning("LLM provider error code=%s", exc.error_code)
        return JSONResponse(
            status_code=503,
            content={"error_code": exc.error_code, "detail": "AI reasoning provider temporarily unavailable."},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled application error type=%s", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"error_code": "INTERNAL_ERROR", "detail": "An unexpected internal error occurred."},
        )

    app.include_router(health_router)
    app.include_router(businesses_router)
    app.include_router(appointments_router)
    app.include_router(calls_router)
    app.include_router(voice_router)
    app.include_router(twilio_router)

    assets_dir = FRONTEND_DIST_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    def serve_dashboard():
        """Serve the built React + Tailwind console at root, falling back cleanly if unbuilt."""
        index_html = FRONTEND_DIST_DIR / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        return RedirectResponse(url="/voice-test", status_code=307)

    @app.get("/voice-test", include_in_schema=False)
    def browser_voice_test_page() -> FileResponse:
        """Serve the standalone local browser voice and outbound call testbench."""
        return FileResponse(STATIC_DIR / "voice_test.html")

    return app


app = create_app()
