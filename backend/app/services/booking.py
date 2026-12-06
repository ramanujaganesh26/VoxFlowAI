"""Deterministic appointment booking, availability, and validation engine."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import re
import secrets
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.appointment import Appointment, Customer
from app.models.business import Business, BusinessHour, Service
from app.models.types import utc_now

ACTIVE_APPOINTMENT_STATUSES = ("confirmed", "rescheduled")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class BookingError(Exception):
    """Structured domain exception for deterministic booking rejections."""

    def __init__(self, error_code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class TimeSlot:
    """Validated candidate slot in the business's local timezone."""

    local_date: date
    start_time: time
    end_time: time

    def to_dict(self) -> dict:
        return {
            "date": self.local_date.isoformat(),
            "start_time": self.start_time.strftime("%H:%M"),
            "end_time": self.end_time.strftime("%H:%M"),
            "start_time_12h": _format_time_12h(self.start_time),
            "end_time_12h": _format_time_12h(self.end_time),
        }


def _format_time_12h(value: time) -> str:
    hour = value.hour % 12 or 12
    suffix = "AM" if value.hour < 12 else "PM"
    return f"{hour:02d}:{value.minute:02d} {suffix}"


def parse_date_str(date_str: str) -> date:
    """Parse strict YYYY-MM-DD date string or raise INVALID_DATE."""
    if not isinstance(date_str, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str.strip()):
        raise BookingError(
            "INVALID_DATE",
            f"Invalid date '{date_str}'. Expected strict YYYY-MM-DD format (e.g., 2026-12-08).",
            status_code=422,
        )
    try:
        return date.fromisoformat(date_str.strip())
    except ValueError as exc:
        raise BookingError("INVALID_DATE", f"Calendar date '{date_str}' does not exist.", 422) from exc


def parse_time_str(time_str: str) -> time:
    """Parse 24-hour (HH:MM) or 12-hour (HH:MM AM/PM) time strings deterministically."""
    if not isinstance(time_str, str) or not time_str.strip():
        raise BookingError("INVALID_TIME", "Time cannot be empty. Expected HH:MM or HH:MM AM/PM.", 422)

    cleaned = " ".join(time_str.strip().upper().split())
    match_24 = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", cleaned)
    if match_24:
        hour, minute, second = int(match_24.group(1)), int(match_24.group(2)), int(match_24.group(3) or 0)
        if 0 <= hour <= 23 and 0 <= minute <= 59 and second == 0:
            return time(hour=hour, minute=minute)
        raise BookingError("INVALID_TIME", f"Invalid 24-hour time '{time_str}'.", 422)

    match_12 = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(AM|PM)", cleaned)
    if match_12:
        hour = int(match_12.group(1))
        minute = int(match_12.group(2) or 0)
        meridiem = match_12.group(3)
        if not (1 <= hour <= 12 and 0 <= minute <= 59):
            raise BookingError("INVALID_TIME", f"Invalid 12-hour time '{time_str}'.", 422)
        if meridiem == "AM":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
        return time(hour=hour, minute=minute)

    raise BookingError(
        "INVALID_TIME",
        f"Could not parse time '{time_str}'. Use HH:MM (e.g., 14:30) or HH:MM AM/PM (e.g., 02:30 PM).",
        422,
    )


def _normalize_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class BookingEngine:
    """Transactional, deterministic appointment scheduler backed by SQLite."""

    def __init__(
        self,
        db: Session,
        default_business_slug: str = "aarogya-clinic",
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self.db = db
        self.default_business_slug = default_business_slug
        self.now_provider = now_provider or utc_now

    def _now_local(self, tz_name: str) -> datetime:
        now_utc = self.now_provider()
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        return now_utc.astimezone(ZoneInfo(tz_name))

    def get_business(self, business_slug: str | None = None) -> Business:
        """Load target business with hours and services, or raise BUSINESS_NOT_FOUND."""
        slug = (business_slug or self.default_business_slug).strip().lower()
        stmt = (
            select(Business)
            .options(selectinload(Business.hours), selectinload(Business.services))
            .where(Business.slug == slug)
        )
        business = self.db.scalar(stmt)
        if business is None:
            raise BookingError("BUSINESS_NOT_FOUND", f"Business '{slug}' was not found.", 404)
        return business

    def resolve_service(self, business: Business, service_query: str) -> Service:
        """Resolve an active service by exact code, exact name, or unambiguous partial name."""
        if not service_query or not service_query.strip():
            raise BookingError("SERVICE_NOT_FOUND", "Service name or code is required.", 422)

        active_services = [svc for svc in business.services if svc.is_active]
        needle_raw = service_query.strip().lower()
        needle_norm = _normalize_text(service_query)

        for svc in active_services:
            if svc.code.lower() == needle_raw or svc.name.lower() == needle_raw:
                return svc
        for svc in active_services:
            if _normalize_text(svc.code) == needle_norm or _normalize_text(svc.name) == needle_norm:
                return svc

        matches = [
            svc
            for svc in active_services
            if needle_norm and (needle_norm in _normalize_text(svc.name) or needle_norm in _normalize_text(svc.code))
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(m.name for m in matches)
            raise BookingError(
                "AMBIGUOUS_SERVICE",
                f"Service '{service_query}' matched multiple options: {names}. Please specify one.",
                422,
            )

        available = ", ".join(f"{s.name} ({s.code})" for s in active_services)
        raise BookingError(
            "SERVICE_NOT_FOUND",
            f"Service '{service_query}' is not offered by {business.name}. Available services: {available}.",
            404,
        )

    def _get_day_hours(self, business: Business, target_date: date) -> BusinessHour | None:
        dow = target_date.weekday()
        for entry in business.hours:
            if entry.day_of_week == dow:
                return entry
        return None

    def get_business_hours(
        self,
        business_slug: str | None = None,
        target_date: str | None = None,
    ) -> dict:
        """Return business operating hours, services, and optional date-specific schedule."""
        business = self.get_business(business_slug)
        weekly_hours = []
        for entry in sorted(business.hours, key=lambda h: h.day_of_week):
            weekly_hours.append(
                {
                    "day_of_week": entry.day_of_week,
                    "day_name": DAY_NAMES[entry.day_of_week],
                    "is_closed": entry.is_closed,
                    "open_time": entry.open_time.strftime("%H:%M") if entry.open_time else None,
                    "close_time": entry.close_time.strftime("%H:%M") if entry.close_time else None,
                    "break_start": entry.break_start.strftime("%H:%M") if entry.break_start else None,
                    "break_end": entry.break_end.strftime("%H:%M") if entry.break_end else None,
                }
            )

        result: dict = {
            "business_slug": business.slug,
            "business_name": business.name,
            "business_type": business.business_type,
            "timezone": business.timezone,
            "administrative_only": business.administrative_only,
            "weekly_hours": weekly_hours,
            "services": [
                {
                    "code": svc.code,
                    "name": svc.name,
                    "duration_minutes": svc.duration_minutes,
                    "buffer_minutes": svc.buffer_minutes,
                    "price_display": svc.price_display,
                }
                for svc in business.services
                if svc.is_active
            ],
        }

        if target_date:
            parsed_date = parse_date_str(target_date)
            day_hour = self._get_day_hours(business, parsed_date)
            result["target_date"] = {
                "date": parsed_date.isoformat(),
                "day_name": DAY_NAMES[parsed_date.weekday()],
                "is_closed": True if not day_hour or day_hour.is_closed else False,
                "open_time": day_hour.open_time.strftime("%H:%M") if day_hour and day_hour.open_time else None,
                "close_time": day_hour.close_time.strftime("%H:%M") if day_hour and day_hour.close_time else None,
                "break_start": day_hour.break_start.strftime("%H:%M") if day_hour and day_hour.break_start else None,
                "break_end": day_hour.break_end.strftime("%H:%M") if day_hour and day_hour.break_end else None,
            }

        return result

    def _validate_date_horizon(self, business: Business, target_date: date) -> None:
        now_local = self._now_local(business.timezone)
        today_local = now_local.date()
        if target_date < today_local:
            raise BookingError(
                "PAST_DATE",
                f"Date {target_date.isoformat()} is in the past (today is {today_local.isoformat()} in {business.timezone}).",
                422,
            )
        max_date = today_local + timedelta(days=business.max_advance_booking_days)
        if target_date > max_date:
            raise BookingError(
                "DATE_OUT_OF_RANGE",
                f"Appointments can only be booked up to {business.max_advance_booking_days} days in advance (latest: {max_date.isoformat()}).",
                422,
            )

    def _active_bookings_for_window(
        self,
        business_id: int,
        window_start_utc: datetime,
        window_end_utc: datetime,
        exclude_appointment_id: int | None = None,
    ) -> list[Appointment]:
        # Expand lower bound by max reasonable buffer (120m) so buffered prior appointments are checked.
        query_start = window_start_utc - timedelta(minutes=120)
        stmt = (
            select(Appointment)
            .options(selectinload(Appointment.service))
            .where(
                Appointment.business_id == business_id,
                Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES),
                Appointment.start_at_utc < window_end_utc,
                Appointment.end_at_utc > query_start,
            )
        )
        if exclude_appointment_id is not None:
            stmt = stmt.where(Appointment.id != exclude_appointment_id)
        return list(self.db.scalars(stmt))

    def _evaluate_slot(
        self,
        business: Business,
        service: Service,
        target_date: date,
        start_time: time,
        exclude_appointment_id: int | None = None,
        existing_bookings: list[Appointment] | None = None,
    ) -> tuple[bool, str, datetime, datetime]:
        """Validate a single slot against hours, breaks, past time, and existing overlaps."""
        tz = ZoneInfo(business.timezone)
        now_local = self._now_local(business.timezone)

        day_hour = self._get_day_hours(business, target_date)
        if day_hour is None or day_hour.is_closed or day_hour.open_time is None or day_hour.close_time is None:
            start_local = datetime.combine(target_date, start_time, tzinfo=tz)
            end_local = start_local + timedelta(minutes=service.duration_minutes)
            return False, "business_closed", start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)

        start_local = datetime.combine(target_date, start_time, tzinfo=tz)
        end_local = start_local + timedelta(minutes=service.duration_minutes)
        reserved_end_local = end_local + timedelta(minutes=service.buffer_minutes)
        open_local = datetime.combine(target_date, day_hour.open_time, tzinfo=tz)
        close_local = datetime.combine(target_date, day_hour.close_time, tzinfo=tz)

        start_utc = start_local.astimezone(timezone.utc)
        end_utc = end_local.astimezone(timezone.utc)
        reserved_end_utc = reserved_end_local.astimezone(timezone.utc)

        if start_local <= now_local:
            return False, "past_time", start_utc, end_utc

        if start_local < open_local or end_local > close_local:
            return False, "outside_business_hours", start_utc, end_utc

        if day_hour.break_start and day_hour.break_end:
            break_start_local = datetime.combine(target_date, day_hour.break_start, tzinfo=tz)
            break_end_local = datetime.combine(target_date, day_hour.break_end, tzinfo=tz)
            if start_local < break_end_local and end_local > break_start_local:
                return False, "during_break", start_utc, end_utc

        bookings = (
            existing_bookings
            if existing_bookings is not None
            else self._active_bookings_for_window(
                business.id,
                start_utc,
                reserved_end_utc,
                exclude_appointment_id=exclude_appointment_id,
            )
        )
        overlap_count = 0
        for appt in bookings:
            if exclude_appointment_id is not None and appt.id == exclude_appointment_id:
                continue
            appt_buf = appt.service.buffer_minutes if appt.service else 0
            appt_reserved_end = appt.end_at_utc + timedelta(minutes=appt_buf)
            if appt.start_at_utc < reserved_end_utc and appt_reserved_end > start_utc:
                overlap_count += 1

        if overlap_count >= business.max_concurrent_capacity:
            return False, "slot_already_booked", start_utc, end_utc

        return True, "available", start_utc, end_utc

    def _list_day_open_slots(
        self,
        business: Business,
        service: Service,
        target_date: date,
        exclude_appointment_id: int | None = None,
    ) -> list[TimeSlot]:
        day_hour = self._get_day_hours(business, target_date)
        if day_hour is None or day_hour.is_closed or day_hour.open_time is None or day_hour.close_time is None:
            return []

        tz = ZoneInfo(business.timezone)
        day_start_utc = datetime.combine(target_date, day_hour.open_time, tzinfo=tz).astimezone(timezone.utc)
        day_end_utc = datetime.combine(target_date, day_hour.close_time, tzinfo=tz).astimezone(timezone.utc)
        day_bookings = self._active_bookings_for_window(
            business.id,
            day_start_utc,
            day_end_utc + timedelta(minutes=service.buffer_minutes),
            exclude_appointment_id=exclude_appointment_id,
        )

        slots: list[TimeSlot] = []
        cursor = datetime.combine(target_date, day_hour.open_time, tzinfo=tz)
        close_dt = datetime.combine(target_date, day_hour.close_time, tzinfo=tz)
        step = timedelta(minutes=business.slot_interval_minutes)
        duration = timedelta(minutes=service.duration_minutes)

        while cursor + duration <= close_dt:
            candidate_time = cursor.time()
            is_ok, _, _, _ = self._evaluate_slot(
                business=business,
                service=service,
                target_date=target_date,
                start_time=candidate_time,
                exclude_appointment_id=exclude_appointment_id,
                existing_bookings=day_bookings,
            )
            if is_ok:
                slots.append(
                    TimeSlot(
                        local_date=target_date,
                        start_time=candidate_time,
                        end_time=(cursor + duration).time(),
                    )
                )
            cursor += step

        return slots

    def check_availability(
        self,
        service: str,
        date_str: str,
        preferred_time: str | None = None,
        business_slug: str | None = None,
    ) -> dict:
        """Check availability for a service/date and compute genuine alternative slots."""
        business = self.get_business(business_slug)
        resolved_service = self.resolve_service(business, service)
        target_date = parse_date_str(date_str)
        self._validate_date_horizon(business, target_date)

        day_hour = self._get_day_hours(business, target_date)
        is_open = bool(day_hour and not day_hour.is_closed and day_hour.open_time and day_hour.close_time)
        available_slots = self._list_day_open_slots(business, resolved_service, target_date)

        requested_time: time | None = None
        is_requested_available: bool | None = None
        reason = "open" if is_open else "business_closed"

        if preferred_time is not None and preferred_time.strip():
            requested_time = parse_time_str(preferred_time)
            is_ok, reason, _, _ = self._evaluate_slot(
                business=business,
                service=resolved_service,
                target_date=target_date,
                start_time=requested_time,
            )
            is_requested_available = is_ok

        # Pick nearest alternative slots if requested time is unavailable or day has none
        next_slots: list[TimeSlot] = []
        if requested_time is not None and not is_requested_available and available_slots:
            req_minutes = requested_time.hour * 60 + requested_time.minute
            sorted_nearest = sorted(
                available_slots,
                key=lambda s: abs((s.start_time.hour * 60 + s.start_time.minute) - req_minutes),
            )
            next_slots = sorted_nearest[:5]
        elif not available_slots:
            today_limit = self._now_local(business.timezone).date() + timedelta(
                days=business.max_advance_booking_days
            )
            for offset in range(1, 8):
                next_day = target_date + timedelta(days=offset)
                if next_day > today_limit:
                    break
                candidate_day_slots = self._list_day_open_slots(business, resolved_service, next_day)
                for slot in candidate_day_slots:
                    next_slots.append(slot)
                    if len(next_slots) >= 5:
                        break
                if len(next_slots) >= 5:
                    break

        return {
            "business_slug": business.slug,
            "business_name": business.name,
            "timezone": business.timezone,
            "service_code": resolved_service.code,
            "service_name": resolved_service.name,
            "duration_minutes": resolved_service.duration_minutes,
            "date": target_date.isoformat(),
            "is_business_open": is_open,
            "requested_time": requested_time.strftime("%H:%M") if requested_time else None,
            "is_requested_time_available": is_requested_available,
            "reason": reason,
            "available_slots": [s.to_dict() for s in available_slots],
            "next_available_slots": [s.to_dict() for s in next_slots],
        }

    def _generate_booking_reference(self, local_date: date) -> str:
        date_part = local_date.strftime("%Y%m%d")
        for _ in range(20):
            suffix = "".join(secrets.choice(REF_ALPHABET) for _ in range(4))
            ref = f"VF-{date_part}-{suffix}"
            exists = self.db.scalar(select(Appointment.id).where(Appointment.booking_reference == ref))
            if exists is None:
                return ref
        raise BookingError("REFERENCE_GENERATION_FAILED", "Could not allocate unique booking reference.", 500)

    def _upsert_customer(
        self,
        business_id: int,
        customer_name: str,
        customer_phone: str | None,
    ) -> Customer:
        cleaned_name = " ".join(customer_name.strip().split())
        cleaned_phone = customer_phone.strip() if customer_phone and customer_phone.strip() else None

        customer: Customer | None = None
        if cleaned_phone:
            customer = self.db.scalar(
                select(Customer).where(
                    Customer.business_id == business_id,
                    Customer.phone_number == cleaned_phone,
                )
            )
        if customer is None:
            customer = Customer(
                business_id=business_id,
                full_name=cleaned_name,
                phone_number=cleaned_phone,
            )
            self.db.add(customer)
            self.db.flush()
        else:
            customer.full_name = cleaned_name
        return customer

    def _serialize_appointment(self, appt: Appointment) -> dict:
        return {
            "id": appt.id,
            "booking_reference": appt.booking_reference,
            "business_slug": appt.business.slug,
            "business_name": appt.business.name,
            "service_code": appt.service.code,
            "service_name": appt.service.name,
            "duration_minutes": appt.service.duration_minutes,
            "customer_name": appt.customer_name,
            "customer_phone": appt.customer_phone,
            "status": appt.status,
            "local_date": appt.local_date.isoformat(),
            "local_start_time": appt.local_start_time.strftime("%H:%M"),
            "local_end_time": appt.local_end_time.strftime("%H:%M"),
            "timezone": appt.timezone,
            "start_at_utc": appt.start_at_utc.isoformat(),
            "end_at_utc": appt.end_at_utc.isoformat(),
            "explicitly_confirmed": appt.explicitly_confirmed,
            "notes": appt.notes,
            "created_at_utc": appt.created_at_utc.isoformat(),
            "updated_at_utc": appt.updated_at_utc.isoformat(),
        }

    def create_booking(
        self,
        customer_name: str,
        service: str,
        date_str: str,
        start_time_str: str,
        confirmed_by_caller: bool,
        customer_phone: str | None = None,
        notes: str | None = None,
        idempotency_key: str | None = None,
        business_slug: str | None = None,
        call_session_id: int | None = None,
    ) -> tuple[dict, bool]:
        """Create a confirmed appointment transactionally. Returns (appointment_dict, replayed)."""
        if not confirmed_by_caller:
            raise BookingError(
                "CONFIRMATION_REQUIRED",
                "Cannot save booking without explicit caller confirmation. Repeat the details and ask the caller to confirm first.",
                400,
            )

        cleaned_name = " ".join((customer_name or "").strip().split())
        if len(cleaned_name) < 2:
            raise BookingError("INVALID_CUSTOMER_NAME", "Caller's full name must be at least 2 characters.", 422)

        cleaned_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
        if cleaned_idem:
            existing = self.db.scalar(
                select(Appointment)
                .options(selectinload(Appointment.business), selectinload(Appointment.service))
                .where(Appointment.idempotency_key == cleaned_idem)
            )
            if existing is not None:
                return self._serialize_appointment(existing), True

        business = self.get_business(business_slug)
        resolved_service = self.resolve_service(business, service)
        target_date = parse_date_str(date_str)
        self._validate_date_horizon(business, target_date)
        parsed_start = parse_time_str(start_time_str)

        is_ok, reason, start_utc, end_utc = self._evaluate_slot(
            business=business,
            service=resolved_service,
            target_date=target_date,
            start_time=parsed_start,
        )
        if not is_ok:
            alternatives = self.check_availability(
                service=resolved_service.code,
                date_str=target_date.isoformat(),
                preferred_time=parsed_start.strftime("%H:%M"),
                business_slug=business.slug,
            )
            alt_preview = ", ".join(
                f"{s['date']} at {s['start_time']}" for s in alternatives["next_available_slots"][:3]
            )
            detail = f"Requested slot {target_date.isoformat()} at {parsed_start.strftime('%H:%M')} is unavailable ({reason})."
            if alt_preview:
                detail += f" Closest open slots: {alt_preview}."
            raise BookingError("SLOT_UNAVAILABLE", detail, 409)

        tz = ZoneInfo(business.timezone)
        local_end = (start_utc.astimezone(tz) + timedelta(minutes=resolved_service.duration_minutes)).time()
        customer = self._upsert_customer(business.id, cleaned_name, customer_phone)
        booking_ref = self._generate_booking_reference(target_date)

        appointment = Appointment(
            booking_reference=booking_ref,
            business_id=business.id,
            service_id=resolved_service.id,
            customer_id=customer.id,
            call_session_id=call_session_id,
            customer_name=cleaned_name,
            customer_phone=customer.phone_number,
            status="confirmed",
            start_at_utc=start_utc,
            end_at_utc=end_utc,
            timezone=business.timezone,
            local_date=target_date,
            local_start_time=parsed_start,
            local_end_time=local_end,
            explicitly_confirmed=True,
            idempotency_key=cleaned_idem,
            notes=notes.strip() if notes and notes.strip() else None,
        )
        self.db.add(appointment)
        self.db.commit()
        self.db.refresh(appointment)

        loaded = self.db.scalar(
            select(Appointment)
            .options(selectinload(Appointment.business), selectinload(Appointment.service))
            .where(Appointment.id == appointment.id)
        )
        return self._serialize_appointment(loaded), False

    def find_booking(
        self,
        booking_reference: str | None = None,
        customer_name: str | None = None,
        customer_phone: str | None = None,
        date_str: str | None = None,
        business_slug: str | None = None,
        include_cancelled: bool = False,
    ) -> list[dict]:
        """Look up existing bookings from SQLite using exact/case-insensitive filters."""
        stmt = (
            select(Appointment)
            .options(selectinload(Appointment.business), selectinload(Appointment.service))
            .order_by(Appointment.start_at_utc.asc())
        )
        if business_slug:
            business = self.get_business(business_slug)
            stmt = stmt.where(Appointment.business_id == business.id)
        if not include_cancelled:
            stmt = stmt.where(Appointment.status.in_(ACTIVE_APPOINTMENT_STATUSES))
        if booking_reference and booking_reference.strip():
            stmt = stmt.where(Appointment.booking_reference == booking_reference.strip().upper())
        if customer_name and customer_name.strip():
            stmt = stmt.where(Appointment.customer_name.ilike(f"%{customer_name.strip()}%"))
        if customer_phone and customer_phone.strip():
            stmt = stmt.where(Appointment.customer_phone == customer_phone.strip())
        if date_str and date_str.strip():
            parsed_date = parse_date_str(date_str)
            stmt = stmt.where(Appointment.local_date == parsed_date)

        appointments = list(self.db.scalars(stmt.limit(25)))
        return [self._serialize_appointment(a) for a in appointments]

    def reschedule_booking(
        self,
        booking_reference: str,
        new_date_str: str,
        new_start_time_str: str,
        confirmed_by_caller: bool,
        reason: str | None = None,
        idempotency_key: str | None = None,
        business_slug: str | None = None,
    ) -> dict:
        """Reschedule an active appointment after validating new slot availability and business scope."""
        if not confirmed_by_caller:
            raise BookingError(
                "CONFIRMATION_REQUIRED",
                "Cannot reschedule booking without explicit caller confirmation.",
                400,
            )

        ref = (booking_reference or "").strip().upper()
        if not ref:
            raise BookingError("INVALID_REFERENCE", "Booking reference is required.", 422)

        appt = self.db.scalar(
            select(Appointment)
            .options(
                selectinload(Appointment.business).selectinload(Business.hours),
                selectinload(Appointment.business).selectinload(Business.services),
                selectinload(Appointment.service),
            )
            .where(Appointment.booking_reference == ref)
        )
        if appt is None or (
            business_slug and business_slug.strip() and appt.business.slug != business_slug.strip().lower()
        ):
            raise BookingError("BOOKING_NOT_FOUND", f"No booking found with reference '{ref}'.", 404)
        if appt.status == "cancelled":
            raise BookingError("BOOKING_CANCELLED", f"Booking '{ref}' has already been cancelled.", 409)

        target_date = parse_date_str(new_date_str)
        self._validate_date_horizon(appt.business, target_date)
        parsed_start = parse_time_str(new_start_time_str)

        if (
            idempotency_key
            and appt.local_date == target_date
            and appt.local_start_time == parsed_start
            and appt.status == "rescheduled"
        ):
            return self._serialize_appointment(appt)

        is_ok, slot_reason, start_utc, end_utc = self._evaluate_slot(
            business=appt.business,
            service=appt.service,
            target_date=target_date,
            start_time=parsed_start,
            exclude_appointment_id=appt.id,
        )
        if not is_ok:
            raise BookingError(
                "SLOT_UNAVAILABLE",
                f"Requested new slot {target_date.isoformat()} at {parsed_start.strftime('%H:%M')} is unavailable ({slot_reason}).",
                409,
            )

        tz = ZoneInfo(appt.business.timezone)
        local_end = (start_utc.astimezone(tz) + timedelta(minutes=appt.service.duration_minutes)).time()

        appt.local_date = target_date
        appt.local_start_time = parsed_start
        appt.local_end_time = local_end
        appt.start_at_utc = start_utc
        appt.end_at_utc = end_utc
        appt.status = "rescheduled"
        if reason and reason.strip():
            prefix = f"{appt.notes}\n" if appt.notes else ""
            appt.notes = f"{prefix}Rescheduled: {reason.strip()}"

        self.db.commit()
        self.db.refresh(appt)
        return self._serialize_appointment(appt)

    def cancel_booking(
        self,
        booking_reference: str,
        confirmed_by_caller: bool,
        reason: str | None = None,
        business_slug: str | None = None,
    ) -> dict:
        """Cancel an existing appointment within optional business scope and release its time slot."""
        if not confirmed_by_caller:
            raise BookingError(
                "CONFIRMATION_REQUIRED",
                "Cannot cancel booking without explicit caller confirmation.",
                400,
            )

        ref = (booking_reference or "").strip().upper()
        if not ref:
            raise BookingError("INVALID_REFERENCE", "Booking reference is required.", 422)

        appt = self.db.scalar(
            select(Appointment)
            .options(selectinload(Appointment.business), selectinload(Appointment.service))
            .where(Appointment.booking_reference == ref)
        )
        if appt is None or (
            business_slug and business_slug.strip() and appt.business.slug != business_slug.strip().lower()
        ):
            raise BookingError("BOOKING_NOT_FOUND", f"No booking found with reference '{ref}'.", 404)
        if appt.status == "cancelled":
            return self._serialize_appointment(appt)

        appt.status = "cancelled"
        appt.cancelled_at_utc = self.now_provider()
        appt.cancellation_reason = reason.strip() if reason and reason.strip() else "Caller requested cancellation"
        self.db.commit()
        self.db.refresh(appt)
        return self._serialize_appointment(appt)
