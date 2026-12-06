"""Synthetic seed data for small clinics, salons, and automobile service businesses."""

from datetime import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.business import Business, BusinessHour, Service


def seed_default_businesses(db: Session, default_timezone: str = "Asia/Kolkata") -> None:
    """Seed synthetic demo businesses, operating hours, and services idempotently."""
    existing = db.scalar(select(Business.id).limit(1))
    if existing is not None:
        return

    clinic = Business(
        slug="aarogya-clinic",
        name="Aarogya Care Clinic",
        business_type="clinic",
        timezone=default_timezone,
        greeting_disclosure=(
            "Hello! Thank you for calling Aarogya Care Clinic. "
            "You are speaking with VoxFlow AI, an automated AI receptionist. "
            "I can help you check appointment availability or book, reschedule, or cancel an administrative visit. "
            "How may I help you today?"
        ),
        administrative_only=True,
        slot_interval_minutes=15,
        max_advance_booking_days=90,
        max_concurrent_capacity=1,
        custom_system_instructions=(
            "Administrative clinic receptionist duties only. "
            "Never provide medical advice, diagnosis, prescriptions, or clinical triage."
        ),
    )
    clinic.hours = [
        BusinessHour(
            day_of_week=day,
            is_closed=False,
            open_time=time(9, 0),
            close_time=time(18, 0),
            break_start=time(13, 0),
            break_end=time(14, 0),
        )
        for day in range(5)
    ] + [
        BusinessHour(
            day_of_week=5,
            is_closed=False,
            open_time=time(9, 30),
            close_time=time(14, 0),
        ),
        BusinessHour(day_of_week=6, is_closed=True),
    ]
    clinic.services = [
        Service(
            code="general-consultation",
            name="General Consultation",
            description="Standard administrative appointment slot with a general physician.",
            duration_minutes=30,
            buffer_minutes=0,
            price_display="INR 500",
            is_active=True,
        ),
        Service(
            code="follow-up-visit",
            name="Follow-Up Visit",
            description="Short follow-up review appointment.",
            duration_minutes=15,
            buffer_minutes=0,
            price_display="INR 300",
            is_active=True,
        ),
        Service(
            code="diagnostic-lab-panel",
            name="Diagnostic Lab Panel",
            description="Scheduled morning or afternoon diagnostic sample collection slot.",
            duration_minutes=45,
            buffer_minutes=15,
            price_display="INR 1200",
            is_active=True,
        ),
        Service(
            code="dental-checkup",
            name="Dental Checkup",
            description="Routine dental examination and cleaning slot.",
            duration_minutes=60,
            buffer_minutes=0,
            price_display="INR 900",
            is_active=True,
        ),
    ]

    salon = Business(
        slug="lumina-salon",
        name="Lumina Hair & Skin Studio",
        business_type="salon",
        timezone=default_timezone,
        greeting_disclosure=(
            "Hello! Thank you for calling Lumina Hair & Skin Studio. "
            "You are speaking with VoxFlow AI, an automated AI receptionist. "
            "How may I assist you with your salon appointment today?"
        ),
        administrative_only=False,
        slot_interval_minutes=15,
        max_advance_booking_days=60,
        max_concurrent_capacity=1,
    )
    salon.hours = [
        BusinessHour(
            day_of_week=day,
            is_closed=(day == 1),  # Closed Tuesdays
            open_time=None if day == 1 else time(10, 0),
            close_time=None if day == 1 else time(20, 0),
        )
        for day in range(7)
    ]
    salon.services = [
        Service(
            code="haircut-styling",
            name="Haircut & Styling",
            description="Precision haircut, wash, and blow-dry styling.",
            duration_minutes=45,
            buffer_minutes=0,
            price_display="INR 700",
            is_active=True,
        ),
        Service(
            code="hair-color",
            name="Hair Coloring Session",
            description="Full hair color application and conditioning.",
            duration_minutes=90,
            buffer_minutes=15,
            price_display="INR 2800",
            is_active=True,
        ),
        Service(
            code="express-facial",
            name="Express Facial",
            description="Rejuvenating 60-minute skincare session.",
            duration_minutes=60,
            buffer_minutes=0,
            price_display="INR 1500",
            is_active=True,
        ),
    ]

    auto_service = Business(
        slug="torquepro-auto",
        name="TorquePro Auto Care",
        business_type="auto_service",
        timezone=default_timezone,
        greeting_disclosure=(
            "Hello! Thank you for calling TorquePro Auto Care. "
            "You are speaking with VoxFlow AI, an automated AI service desk receptionist. "
            "How can I help schedule your vehicle service today?"
        ),
        administrative_only=False,
        slot_interval_minutes=30,
        max_advance_booking_days=60,
        max_concurrent_capacity=1,
    )
    auto_service.hours = [
        BusinessHour(
            day_of_week=day,
            is_closed=(day == 6),
            open_time=None if day == 6 else time(8, 30),
            close_time=None if day == 6 else time(18, 30),
            break_start=None if day == 6 else time(13, 0),
            break_end=None if day == 6 else time(14, 0),
        )
        for day in range(7)
    ]
    auto_service.services = [
        Service(
            code="oil-change",
            name="Oil & Filter Change",
            description="Engine oil replacement and multi-point fluid check.",
            duration_minutes=45,
            buffer_minutes=15,
            price_display="INR 1800",
            is_active=True,
        ),
        Service(
            code="periodic-service",
            name="Periodic Full Service",
            description="Comprehensive periodic vehicle inspection and maintenance.",
            duration_minutes=120,
            buffer_minutes=0,
            price_display="INR 4500",
            is_active=True,
        ),
        Service(
            code="brake-inspection",
            name="Brake & Alignment Check",
            description="Brake pad, rotor, and wheel alignment check.",
            duration_minutes=60,
            buffer_minutes=0,
            price_display="INR 1400",
            is_active=True,
        ),
    ]

    db.add_all([clinic, salon, auto_service])
    db.commit()
