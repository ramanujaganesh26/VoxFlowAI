"""Appointment availability, booking, lookup, reschedule, and cancellation endpoints."""

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.schemas.appointment import (
    AppointmentCancelRequest,
    AppointmentCreateRequest,
    AppointmentOut,
    AppointmentRescheduleRequest,
    AvailabilityCheckRequest,
    AvailabilityCheckResponse,
)
from app.security import require_admin_access
from app.services.booking import BookingEngine, BookingError

router = APIRouter(prefix="/api/v1/appointments", tags=["Appointments"])


def _engine(db: Session, settings: Settings) -> BookingEngine:
    return BookingEngine(db=db, default_business_slug=settings.default_business_slug)


@router.get("/hours")
def get_hours_snapshot(
    business_slug: str | None = None,
    target_date: str | None = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Get operating hours and services from the booking engine."""
    return _engine(db, settings).get_business_hours(
        business_slug=business_slug, target_date=target_date
    )


@router.post("/availability", response_model=AvailabilityCheckResponse)
def check_availability(
    payload: AvailabilityCheckRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AvailabilityCheckResponse:
    """Check real database availability and return genuine alternative slots."""
    result = _engine(db, settings).check_availability(
        service=payload.service,
        date_str=payload.date,
        preferred_time=payload.preferred_time,
        business_slug=payload.business_slug,
    )
    return AvailabilityCheckResponse.model_validate(result)


@router.post("", response_model=AppointmentOut, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_admin_access)])
def create_appointment(
    payload: AppointmentCreateRequest,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AppointmentOut:
    """Persist a confirmed appointment transactionally (with optional idempotency key)."""
    call_session_id: int | None = None
    if payload.call_session_uuid:
        from app.services.call_session import CallSessionService

        session = CallSessionService(db, settings.default_business_slug).get_session(payload.call_session_uuid)
        call_session_id = session.id

    appt_dict, replayed = _engine(db, settings).create_booking(
        customer_name=payload.customer_name,
        service=payload.service,
        date_str=payload.date,
        start_time_str=payload.start_time,
        confirmed_by_caller=payload.confirmed_by_caller,
        customer_phone=payload.customer_phone,
        notes=payload.notes,
        idempotency_key=payload.idempotency_key,
        business_slug=payload.business_slug,
        call_session_id=call_session_id,
    )
    if replayed:
        response.status_code = status.HTTP_200_OK
    return AppointmentOut.model_validate(appt_dict)


@router.get("", response_model=list[AppointmentOut], dependencies=[Depends(require_admin_access)])
def list_or_find_appointments(
    booking_reference: str | None = Query(default=None),
    customer_name: str | None = Query(default=None),
    customer_phone: str | None = Query(default=None),
    date: str | None = Query(default=None),
    business_slug: str | None = Query(default=None),
    include_cancelled: bool = Query(default=False),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[AppointmentOut]:
    """Query persisted appointments by reference, customer, or local date."""
    items = _engine(db, settings).find_booking(
        booking_reference=booking_reference,
        customer_name=customer_name,
        customer_phone=customer_phone,
        date_str=date,
        business_slug=business_slug,
        include_cancelled=include_cancelled,
    )
    return [AppointmentOut.model_validate(item) for item in items]


@router.get("/{booking_reference}", response_model=AppointmentOut, dependencies=[Depends(require_admin_access)])
def get_appointment(
    booking_reference: str,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AppointmentOut:
    """Fetch a single appointment by its unique booking reference with optional business scoping."""
    items = _engine(db, settings).find_booking(
        booking_reference=booking_reference,
        business_slug=business_slug,
        include_cancelled=True,
    )
    if not items:
        raise BookingError("BOOKING_NOT_FOUND", f"No booking found with reference '{booking_reference}'.", 404)
    return AppointmentOut.model_validate(items[0])


@router.post("/{booking_reference}/reschedule", response_model=AppointmentOut, dependencies=[Depends(require_admin_access)])
def reschedule_appointment(
    booking_reference: str,
    payload: AppointmentRescheduleRequest,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AppointmentOut:
    """Reschedule an existing appointment to a new verified open slot."""
    appt = _engine(db, settings).reschedule_booking(
        booking_reference=booking_reference,
        new_date_str=payload.new_date,
        new_start_time_str=payload.new_start_time,
        confirmed_by_caller=payload.confirmed_by_caller,
        reason=payload.reason,
        idempotency_key=payload.idempotency_key,
        business_slug=business_slug,
    )
    return AppointmentOut.model_validate(appt)


@router.post("/{booking_reference}/cancel", response_model=AppointmentOut, dependencies=[Depends(require_admin_access)])
def cancel_appointment(
    booking_reference: str,
    payload: AppointmentCancelRequest,
    business_slug: str | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AppointmentOut:
    """Cancel an appointment and free its time slot."""
    appt = _engine(db, settings).cancel_booking(
        booking_reference=booking_reference,
        confirmed_by_caller=payload.confirmed_by_caller,
        reason=payload.reason,
        business_slug=business_slug,
    )
    return AppointmentOut.model_validate(appt)
