"""Pydantic schemas for business configuration, operating hours, and services."""

from datetime import time

from pydantic import BaseModel, ConfigDict, Field


class BusinessHourOut(BaseModel):
    """Operating hours for one day of the week."""

    day_of_week: int = Field(ge=0, le=6)
    day_name: str
    is_closed: bool
    open_time: time | None = None
    close_time: time | None = None
    break_start: time | None = None
    break_end: time | None = None

    model_config = ConfigDict(from_attributes=True)


class BusinessHourUpdate(BaseModel):
    """Payload to configure one day's operating hours."""

    day_of_week: int = Field(ge=0, le=6)
    is_closed: bool = False
    open_time: time | None = None
    close_time: time | None = None
    break_start: time | None = None
    break_end: time | None = None


class ServiceOut(BaseModel):
    """Bookable service specification."""

    id: int
    code: str
    name: str
    description: str
    duration_minutes: int
    buffer_minutes: int
    price_display: str | None = None
    is_active: bool

    model_config = ConfigDict(from_attributes=True)


class ServiceCreate(BaseModel):
    """Payload to create or update a bookable service."""

    code: str = Field(min_length=2, max_length=80)
    name: str = Field(min_length=2, max_length=160)
    description: str = ""
    duration_minutes: int = Field(ge=5, le=480)
    buffer_minutes: int = Field(default=0, ge=0, le=120)
    price_display: str | None = None
    is_active: bool = True


class BusinessOut(BaseModel):
    """Complete business profile with operating hours and active services."""

    id: int
    slug: str
    name: str
    business_type: str
    timezone: str
    greeting_disclosure: str
    administrative_only: bool
    slot_interval_minutes: int
    max_advance_booking_days: int
    max_concurrent_capacity: int
    services: list[ServiceOut]

    model_config = ConfigDict(from_attributes=True)
