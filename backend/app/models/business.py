"""ORM models for businesses, operating hours, and bookable services."""

from datetime import datetime, time
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, Time, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.types import UTCDateTime, utc_now

if TYPE_CHECKING:
    from app.models.appointment import Appointment, Customer
    from app.models.call import CallSession


class Business(Base):
    """Configured business entity served by the AI receptionist."""

    __tablename__ = "businesses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    business_type: Mapped[str] = mapped_column(String(40), default="clinic")
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    greeting_disclosure: Mapped[str] = mapped_column(Text)
    administrative_only: Mapped[bool] = mapped_column(Boolean, default=True)
    slot_interval_minutes: Mapped[int] = mapped_column(Integer, default=15)
    max_advance_booking_days: Mapped[int] = mapped_column(Integer, default=90)
    max_concurrent_capacity: Mapped[int] = mapped_column(Integer, default=1)
    custom_system_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now)
    updated_at_utc: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, onupdate=utc_now)

    hours: Mapped[list["BusinessHour"]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
        order_by="BusinessHour.day_of_week",
    )
    services: Mapped[list["Service"]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
        order_by="Service.id",
    )
    customers: Mapped[list["Customer"]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
    )
    appointments: Mapped[list["Appointment"]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
    )
    call_sessions: Mapped[list["CallSession"]] = relationship(
        back_populates="business",
        cascade="all, delete-orphan",
    )


class BusinessHour(Base):
    """Weekly operating schedule (0 = Monday .. 6 = Sunday) with optional break window."""

    __tablename__ = "business_hours"
    __table_args__ = (UniqueConstraint("business_id", "day_of_week", name="uq_business_day"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    day_of_week: Mapped[int] = mapped_column(Integer)
    is_closed: Mapped[bool] = mapped_column(Boolean, default=False)
    open_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    close_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    break_start: Mapped[time | None] = mapped_column(Time, nullable=True)
    break_end: Mapped[time | None] = mapped_column(Time, nullable=True)

    business: Mapped["Business"] = relationship(back_populates="hours")


class Service(Base):
    """Bookable service with explicit duration and optional prep buffer."""

    __tablename__ = "services"
    __table_args__ = (UniqueConstraint("business_id", "code", name="uq_business_service_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    business_id: Mapped[int] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    code: Mapped[str] = mapped_column(String(80), index=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    duration_minutes: Mapped[int] = mapped_column(Integer)
    buffer_minutes: Mapped[int] = mapped_column(Integer, default=0)
    price_display: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    business: Mapped["Business"] = relationship(back_populates="services")
    appointments: Mapped[list["Appointment"]] = relationship(back_populates="service")
