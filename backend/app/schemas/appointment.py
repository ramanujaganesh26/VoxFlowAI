"""Pydantic schemas for appointment availability, creation, lookup, and updates."""

from datetime import date, datetime, time

from pydantic import BaseModel, ConfigDict, Field


class TimeSlotOut(BaseModel):
    """Concrete local-time slot returned from availability checks."""

    date: date
    start_time: time
    end_time: time
    start_time_12h: str
    end_time_12h: str


class AvailabilityCheckRequest(BaseModel):
    """Parameters for checking real database slot availability."""

    business_slug: str | None = None
    service: str = Field(min_length=1, description="Service code or name")
    date: str = Field(description="Target date in YYYY-MM-DD format")
    preferred_time: str | None = Field(
        default=None, description="Optional preferred start time (HH:MM or 10:30 AM)"
    )


class AvailabilityCheckResponse(BaseModel):
    """Deterministic availability result calculated directly from SQLite."""

    business_slug: str
    business_name: str
    timezone: str
    service_code: str
    service_name: str
    duration_minutes: int
    date: date
    is_business_open: bool
    requested_time: time | None = None
    is_requested_time_available: bool | None = None
    reason: str
    available_slots: list[TimeSlotOut]
    next_available_slots: list[TimeSlotOut] = Field(default_factory=list)


class AppointmentCreateRequest(BaseModel):
    """Transactional appointment booking payload."""

    business_slug: str | None = None
    customer_name: str = Field(min_length=2, max_length=160)
    customer_phone: str | None = Field(default=None, max_length=32)
    service: str = Field(min_length=1, description="Service code or name")
    date: str = Field(description="Appointment date in YYYY-MM-DD format")
    start_time: str = Field(description="Appointment start time (HH:MM or 10:30 AM)")
    confirmed_by_caller: bool = Field(
        default=False,
        description="Must be explicitly True after caller confirms the details.",
    )
    notes: str | None = Field(default=None, max_length=500)
    idempotency_key: str | None = Field(default=None, max_length=128)
    call_session_uuid: str | None = Field(default=None, max_length=64)


class AppointmentRescheduleRequest(BaseModel):
    """Reschedule an existing booking to a new verified slot."""

    new_date: str = Field(description="New date in YYYY-MM-DD format")
    new_start_time: str = Field(description="New start time (HH:MM or 10:30 AM)")
    confirmed_by_caller: bool = Field(default=False)
    reason: str | None = Field(default=None, max_length=300)
    idempotency_key: str | None = Field(default=None, max_length=128)


class AppointmentCancelRequest(BaseModel):
    """Cancel an existing booking."""

    confirmed_by_caller: bool = Field(default=False)
    reason: str | None = Field(default=None, max_length=300)


class AppointmentOut(BaseModel):
    """Persisted appointment returned by API and booking engine."""

    id: int
    booking_reference: str
    business_slug: str
    business_name: str
    service_code: str
    service_name: str
    duration_minutes: int
    customer_name: str
    customer_phone: str | None = None
    status: str
    local_date: date
    local_start_time: time
    local_end_time: time
    timezone: str
    start_at_utc: datetime
    end_at_utc: datetime
    explicitly_confirmed: bool
    notes: str | None = None
    created_at_utc: datetime
    updated_at_utc: datetime

    model_config = ConfigDict(from_attributes=True)
