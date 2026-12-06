"""Automated tests for the deterministic BookingEngine (Phase 2)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.services.booking import BookingEngine, BookingError


def test_successful_booking_and_reference_generation(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Confirm booking succeeds, stores Asia/Kolkata + UTC bounds, and generates unique reference."""
    engine = BookingEngine(db_session, now_provider=lambda: fixed_now_utc)

    availability = engine.check_availability(
        service="General Consultation",
        date_str="2026-12-08",  # Tuesday
        preferred_time="10:30 AM",
    )
    assert availability["is_business_open"] is True
    assert availability["is_requested_time_available"] is True
    assert availability["requested_time"] == "10:30"

    appt, replayed = engine.create_booking(
        customer_name="Riya Sharma",
        customer_phone="+91-90000-00001",
        service="general-consultation",
        date_str="2026-12-08",
        start_time_str="10:30",
        confirmed_by_caller=True,
    )
    assert replayed is False
    assert appt["booking_reference"].startswith("VF-20261208-")
    assert appt["status"] == "confirmed"
    assert appt["timezone"] == "Asia/Kolkata"
    assert appt["local_start_time"] == "10:30"
    assert appt["local_end_time"] == "11:00"
    assert appt["explicitly_confirmed"] is True

    found = engine.find_booking(booking_reference=appt["booking_reference"])
    assert len(found) == 1
    assert found[0]["customer_name"] == "Riya Sharma"


def test_unconfirmed_appointment_rejected(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Reject creating an appointment if explicit caller confirmation is False."""
    engine = BookingEngine(db_session, now_provider=lambda: fixed_now_utc)

    with pytest.raises(BookingError) as exc_info:
        engine.create_booking(
            customer_name="Aarav Mehta",
            service="general-consultation",
            date_str="2026-12-08",
            start_time_str="11:00",
            confirmed_by_caller=False,
        )
    assert exc_info.value.error_code == "CONFIRMATION_REQUIRED"
    assert engine.find_booking(customer_name="Aarav Mehta") == []


def test_unavailable_slots_overlap_break_closed_and_alternatives(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Reject double-booking, lunch breaks, outside-hours, and Sunday closed slots while offering alternatives."""
    engine = BookingEngine(db_session, now_provider=lambda: fixed_now_utc)

    # Book 10:00 - 10:30
    first, _ = engine.create_booking(
        customer_name="Priya Nair",
        service="general-consultation",
        date_str="2026-12-08",
        start_time_str="10:00",
        confirmed_by_caller=True,
    )
    assert first["local_end_time"] == "10:30"

    # Overlapping 10:15 slot for 30-min consultation must fail
    check_overlap = engine.check_availability(
        service="general-consultation",
        date_str="2026-12-08",
        preferred_time="10:15",
    )
    assert check_overlap["is_requested_time_available"] is False
    assert check_overlap["reason"] == "slot_already_booked"
    assert len(check_overlap["next_available_slots"]) > 0
    assert all(slot["start_time"] != "10:15" for slot in check_overlap["available_slots"])

    with pytest.raises(BookingError) as overlap_err:
        engine.create_booking(
            customer_name="Kabir Rao",
            service="general-consultation",
            date_str="2026-12-08",
            start_time_str="10:15",
            confirmed_by_caller=True,
        )
    assert overlap_err.value.error_code == "SLOT_UNAVAILABLE"

    # Lunch break (13:00-14:00) must be rejected
    check_break = engine.check_availability(
        service="general-consultation",
        date_str="2026-12-08",
        preferred_time="13:00",
    )
    assert check_break["is_requested_time_available"] is False
    assert check_break["reason"] == "during_break"

    # Outside hours (17:45 for 30m ends at 18:15 > 18:00 close) must be rejected
    check_late = engine.check_availability(
        service="general-consultation",
        date_str="2026-12-08",
        preferred_time="17:45",
    )
    assert check_late["is_requested_time_available"] is False
    assert check_late["reason"] == "outside_business_hours"

    # Sunday (2026-12-13) is closed; must suggest next week's open slots
    check_sunday = engine.check_availability(
        service="general-consultation",
        date_str="2026-12-13",
        preferred_time="10:00",
    )
    assert check_sunday["is_business_open"] is False
    assert check_sunday["is_requested_time_available"] is False
    assert check_sunday["reason"] == "business_closed"
    assert len(check_sunday["next_available_slots"]) > 0
    assert check_sunday["next_available_slots"][0]["date"] == "2026-12-14"


def test_buffered_service_duration_blocks_cleanup_window(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Service with 45m duration + 15m buffer blocks 60m total from colliding with next booking."""
    engine = BookingEngine(db_session, now_provider=lambda: fixed_now_utc)

    lab, _ = engine.create_booking(
        customer_name="Neha Kapoor",
        service="diagnostic-lab-panel",  # 45m + 15m buffer => blocks 09:30..10:30
        date_str="2026-12-08",
        start_time_str="09:30",
        confirmed_by_caller=True,
    )
    assert lab["local_end_time"] == "10:15"

    # 10:15 overlaps the 15-minute cleanup buffer
    blocked = engine.check_availability(
        service="follow-up-visit",
        date_str="2026-12-08",
        preferred_time="10:15",
    )
    assert blocked["is_requested_time_available"] is False

    # 10:30 is open immediately after buffer
    open_after = engine.check_availability(
        service="follow-up-visit",
        date_str="2026-12-08",
        preferred_time="10:30",
    )
    assert open_after["is_requested_time_available"] is True


def test_invalid_dates_past_dates_and_bad_times(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Reject malformed dates, nonexistent calendar dates, past dates, and invalid times."""
    engine = BookingEngine(db_session, now_provider=lambda: fixed_now_utc)

    for bad_date in ("2026-02-30", "tomorrow", "08-12-2026", "2026-13-01"):
        with pytest.raises(BookingError) as exc_info:
            engine.check_availability(service="general-consultation", date_str=bad_date)
        assert exc_info.value.error_code == "INVALID_DATE"

    with pytest.raises(BookingError) as past_err:
        engine.check_availability(service="general-consultation", date_str="2026-12-06")
    assert past_err.value.error_code == "PAST_DATE"

    # Same day past time (08:30 < fixed now 09:00 IST)
    past_slot = engine.check_availability(
        service="general-consultation",
        date_str="2026-12-07",
        preferred_time="08:30",
    )
    assert past_slot["is_requested_time_available"] is False
    assert past_slot["reason"] == "past_time"

    with pytest.raises(BookingError) as time_err:
        engine.create_booking(
            customer_name="Devansh Verma",
            service="general-consultation",
            date_str="2026-12-08",
            start_time_str="25:75",
            confirmed_by_caller=True,
        )
    assert time_err.value.error_code == "INVALID_TIME"


def test_duplicate_idempotent_booking_returns_same_reference(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Duplicate booking request with the same idempotency_key must not create a second row."""
    engine = BookingEngine(db_session, now_provider=lambda: fixed_now_utc)

    first, replayed_1 = engine.create_booking(
        customer_name="Ananya Iyer",
        service="general-consultation",
        date_str="2026-12-09",
        start_time_str="11:00",
        confirmed_by_caller=True,
        idempotency_key="req-dup-001",
    )
    second, replayed_2 = engine.create_booking(
        customer_name="Ananya Iyer",
        service="general-consultation",
        date_str="2026-12-09",
        start_time_str="11:00",
        confirmed_by_caller=True,
        idempotency_key="req-dup-001",
    )

    assert replayed_1 is False
    assert replayed_2 is True
    assert first["booking_reference"] == second["booking_reference"]
    assert len(engine.find_booking(customer_name="Ananya Iyer")) == 1


def test_reschedule_and_cancel_workflow(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Rescheduling moves slot safely and cancelling frees the slot for another caller."""
    engine = BookingEngine(db_session, now_provider=lambda: fixed_now_utc)

    created, _ = engine.create_booking(
        customer_name="Vikram Joshi",
        service="general-consultation",
        date_str="2026-12-08",
        start_time_str="15:00",
        confirmed_by_caller=True,
    )
    ref = created["booking_reference"]

    # Unconfirmed reschedule/cancel rejected
    with pytest.raises(BookingError) as res_err:
        engine.reschedule_booking(ref, "2026-12-08", "16:00", confirmed_by_caller=False)
    assert res_err.value.error_code == "CONFIRMATION_REQUIRED"

    with pytest.raises(BookingError) as can_err:
        engine.cancel_booking(ref, confirmed_by_caller=False)
    assert can_err.value.error_code == "CONFIRMATION_REQUIRED"

    # Confirmed reschedule to 16:00 frees 15:00
    rescheduled = engine.reschedule_booking(
        ref, "2026-12-08", "16:00", confirmed_by_caller=True, reason="Meeting conflict"
    )
    assert rescheduled["status"] == "rescheduled"
    assert rescheduled["local_start_time"] == "16:00"
    assert (
        engine.check_availability("general-consultation", "2026-12-08", "15:00")[
            "is_requested_time_available"
        ]
        is True
    )

    # Cancel frees 16:00
    cancelled = engine.cancel_booking(ref, confirmed_by_caller=True, reason="Caller cancelled")
    assert cancelled["status"] == "cancelled"
    assert (
        engine.check_availability("general-consultation", "2026-12-08", "16:00")[
            "is_requested_time_available"
        ]
        is True
    )


def test_concurrent_double_booking_prevented(
    db_engine: Engine, fixed_now_utc: datetime
) -> None:
    """Two concurrent transactions targeting the same slot must yield exactly 1 success and 1 rejection."""
    TestSession = sessionmaker(bind=db_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    from app.seed import seed_default_businesses

    with TestSession() as s:
        seed_default_businesses(s, default_timezone="Asia/Kolkata")

    def attempt_booking(name: str) -> str:
        with TestSession() as session:
            engine = BookingEngine(session, now_provider=lambda: fixed_now_utc)
            try:
                appt, _ = engine.create_booking(
                    customer_name=name,
                    service="general-consultation",
                    date_str="2026-12-10",
                    start_time_str="10:00",
                    confirmed_by_caller=True,
                )
                return f"BOOKED:{appt['booking_reference']}"
            except BookingError as exc:
                return f"REJECTED:{exc.error_code}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt_booking, ["Caller One", "Caller Two"]))

    booked = [o for o in outcomes if o.startswith("BOOKED:")]
    rejected = [o for o in outcomes if o.startswith("REJECTED:")]
    assert len(booked) == 1
    assert rejected == ["REJECTED:SLOT_UNAVAILABLE"]


def test_salon_and_auto_service_multi_business_rules(
    db_session: Session, fixed_now_utc: datetime
) -> None:
    """Verify multi-business support: salon closed Tuesday and 120m auto periodic service."""
    salon_engine = BookingEngine(
        db_session, default_business_slug="lumina-salon", now_provider=lambda: fixed_now_utc
    )
    # 2026-12-08 is Tuesday (salon closed)
    tuesday = salon_engine.check_availability(service="hair-color", date_str="2026-12-08", preferred_time="11:00")
    assert tuesday["is_business_open"] is False
    assert tuesday["reason"] == "business_closed"

    # Wednesday 2026-12-09 open 10:00..20:00 -> 90m hair-color fits at 18:00
    wednesday_appt, _ = salon_engine.create_booking(
        customer_name="Kavya Menon",
        service="Hair Coloring Session",
        date_str="2026-12-09",
        start_time_str="06:00 PM",
        confirmed_by_caller=True,
    )
    assert wednesday_appt["local_start_time"] == "18:00"
    assert wednesday_appt["local_end_time"] == "19:30"
    assert wednesday_appt["duration_minutes"] == 90

    # Auto service 120m periodic-service cannot span the 13:00-14:00 break
    auto_engine = BookingEngine(
        db_session, default_business_slug="torquepro-auto", now_provider=lambda: fixed_now_utc
    )
    break_overlap = auto_engine.check_availability(
        service="periodic-service",
        date_str="2026-12-08",
        preferred_time="11:30",  # 11:30..13:30 overlaps 13:00..14:00 break
    )
    assert break_overlap["is_requested_time_available"] is False
    assert break_overlap["reason"] == "during_break"

