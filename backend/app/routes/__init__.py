"""API router registration."""

from app.routes.appointments import router as appointments_router
from app.routes.businesses import router as businesses_router
from app.routes.calls import router as calls_router
from app.routes.health import router as health_router
from app.routes.twilio import router as twilio_router
from app.routes.voice import router as voice_router

__all__ = [
    "appointments_router",
    "businesses_router",
    "calls_router",
    "health_router",
    "twilio_router",
    "voice_router",
]
