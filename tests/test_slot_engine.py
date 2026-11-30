"""Exhaustive edge-case tests for the on-demand slot generation engine."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.test import override_settings

from apps.directory.services import create_department, create_doctor_profile
from apps.scheduling.models import ExceptionType
from apps.scheduling.services import (
    add_weekly_schedule,
    create_holiday,
    create_schedule_exception,
)
from apps.scheduling.slots import generate_slots_for_date

User = get_user_model()
IST = ZoneInfo("Asia/Kolkata")


def _make_doctor(
    *,
    email="doc@example.com",
    slot_length=15,
    accepts_online=True,
    is_active=True,
    dept_active=True,
):
    user = User.objects.create_user(
        email=email,
        password="StrongPassword!123",
        full_name="Asha Rao",
    )
    dept = create_department(name=f"Dept-{email}", is_active=dept_active)
    return create_doctor_profile(
        user=user,
        department=dept,
        qualifications="MBBS, MD",
        registration_number=f"REG-{email}",
        consultation_fee=Decimal("500.00"),
        slot_length_minutes=slot_length,
        accepts_online_booking=accepts_online,
        is_active=is_active,
    )


@pytest.mark.django_db
def test_multiple_sessions_and_partial_slot_dropped():
    doc = _make_doctor(slot_length=15)
    # Monday: 09:00-09:40 (only 09:00 and 09:15 fit; 09:30-09:45 exceeds 09:40 -> dropped)
    # and 17:00-17:30 (17:00, 17:15)
    target = date(2026, 12, 7)  # Monday
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(9, 40))
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(17, 0), end_time=time(17, 30))

    now = datetime(2026, 12, 6, 10, 0, tzinfo=IST)
    slots = generate_slots_for_date(doctor=doc, target_date=target, now=now, mode="online")
    local_starts = [s.local_start.time() for s in slots]
    assert local_starts == [time(9, 0), time(9, 15), time(17, 0), time(17, 15)]
    # Verify UTC storage conversion (IST = UTC+05:30 -> 09:00 IST == 03:30 UTC)
    assert slots[0].start_at == datetime(2026, 12, 7, 3, 30, tzinfo=UTC)


@pytest.mark.django_db
def test_lead_time_exact_60_minute_boundary():
    doc = _make_doctor(slot_length=15)
    target = date(2026, 12, 7)
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(11, 0))

    # At 09:00 IST: 09:45 is 45 min ahead (excluded), 10:00 is exactly 60 min ahead (included)
    now = datetime(2026, 12, 7, 9, 0, tzinfo=IST)
    slots = generate_slots_for_date(doctor=doc, target_date=target, now=now, mode="online")
    assert [s.local_start.time() for s in slots] == [
        time(10, 0),
        time(10, 15),
        time(10, 30),
        time(10, 45),
    ]

    # At 09:01 IST: 10:00 is 59 min ahead (excluded), 10:15 is included
    now_plus_1m = datetime(2026, 12, 7, 9, 1, tzinfo=IST)
    slots2 = generate_slots_for_date(doctor=doc, target_date=target, now=now_plus_1m, mode="online")
    assert slots2[0].local_start.time() == time(10, 15)


@pytest.mark.django_db
def test_60_day_window_boundary():
    doc = _make_doctor(slot_length=30)
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    day_60 = (now + timedelta(days=60)).date()  # 2027-01-30 (Saturday)
    add_weekly_schedule(
        doctor=doc, weekday=day_60.weekday(), start_time=time(9, 0), end_time=time(11, 0)
    )

    slots = generate_slots_for_date(doctor=doc, target_date=day_60, now=now, mode="online")
    # 09:00, 09:30, 10:00 (exact 60 days ahead) allowed; 10:30 (> 60 days) excluded
    assert [s.local_start.time() for s in slots] == [time(9, 0), time(9, 30), time(10, 0)]

    day_61 = day_60 + timedelta(days=1)
    add_weekly_schedule(
        doctor=doc, weekday=day_61.weekday(), start_time=time(9, 0), end_time=time(11, 0)
    )
    assert generate_slots_for_date(doctor=doc, target_date=day_61, now=now, mode="online") == []


@pytest.mark.django_db
def test_staff_walkin_allows_in_progress_slot_and_ignores_online_toggle():
    doc = _make_doctor(slot_length=30, accepts_online=False)
    target = date(2026, 12, 7)
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(11, 0))

    # Online mode returns empty because accepts_online_booking=False
    now = datetime(2026, 12, 7, 9, 40, tzinfo=IST)
    assert generate_slots_for_date(doctor=doc, target_date=target, now=now, mode="online") == []

    # Staff walk-in at 09:40: [09:00, 09:30) ended (excluded); [09:30, 10:00) in progress (ok)
    walkin_slots = generate_slots_for_date(
        doctor=doc, target_date=target, now=now, mode="staff_walkin"
    )
    assert [s.local_start.time() for s in walkin_slots] == [
        time(9, 30),
        time(10, 0),
        time(10, 30),
    ]


@pytest.mark.django_db
def test_approved_leave_splits_session_while_pending_leave_does_not():
    doc = _make_doctor(slot_length=30)
    target = date(2026, 12, 7)
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(13, 0))

    # Pending leave should NOT block slots
    create_schedule_exception(
        doctor=doc,
        start_dt=datetime(2026, 12, 7, 10, 0, tzinfo=IST),
        end_dt=datetime(2026, 12, 7, 12, 0, tzinfo=IST),
        exception_type=ExceptionType.LEAVE,
        reason="Pending leave",
        auto_approve=False,
    )
    now = datetime(2026, 12, 6, 8, 0, tzinfo=IST)
    all_slots = generate_slots_for_date(doctor=doc, target_date=target, now=now, mode="online")
    assert len(all_slots) == 8

    # Approved leave 10:00-11:30 splits session into [09:00,10:00) and [11:30,13:00)
    create_schedule_exception(
        doctor=doc,
        start_dt=datetime(2026, 12, 7, 10, 0, tzinfo=IST),
        end_dt=datetime(2026, 12, 7, 11, 30, tzinfo=IST),
        exception_type=ExceptionType.LEAVE,
        reason="Approved leave",
        auto_approve=True,
    )
    split_slots = generate_slots_for_date(doctor=doc, target_date=target, now=now, mode="online")
    assert [s.local_start.time() for s in split_slots] == [
        time(9, 0),
        time(9, 30),
        time(11, 30),
        time(12, 0),
        time(12, 30),
    ]


@pytest.mark.django_db
def test_holiday_blocks_weekly_but_approved_extra_session_remains_bookable():
    doc = _make_doctor(slot_length=30)
    holiday_date = date(2026, 12, 25)  # Friday
    add_weekly_schedule(
        doctor=doc, weekday=holiday_date.weekday(), start_time=time(9, 0), end_time=time(12, 0)
    )
    create_holiday(holiday_date=holiday_date, name="Public Holiday")

    now = datetime(2026, 12, 20, 8, 0, tzinfo=IST)
    assert generate_slots_for_date(doctor=doc, target_date=holiday_date, now=now) == []

    # Approved extra session on holiday remains bookable
    create_schedule_exception(
        doctor=doc,
        start_dt=datetime(2026, 12, 25, 10, 0, tzinfo=IST),
        end_dt=datetime(2026, 12, 25, 11, 30, tzinfo=IST),
        exception_type=ExceptionType.EXTRA_SESSION,
        reason="Emergency clinic cover",
        auto_approve=True,
    )
    extra_slots = generate_slots_for_date(doctor=doc, target_date=holiday_date, now=now)
    assert [s.local_start.time() for s in extra_slots] == [
        time(10, 0),
        time(10, 30),
        time(11, 0),
    ]


@pytest.mark.django_db
def test_busy_intervals_and_back_to_back_half_open_boundaries():
    doc = _make_doctor(slot_length=30)
    target = date(2026, 12, 7)
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(11, 0))

    busy = [
        (
            datetime(2026, 12, 7, 9, 30, tzinfo=IST),
            datetime(2026, 12, 7, 10, 0, tzinfo=IST),
        )
    ]
    now = datetime(2026, 12, 6, 8, 0, tzinfo=IST)
    slots = generate_slots_for_date(
        doctor=doc, target_date=target, now=now, mode="online", busy_intervals=busy
    )
    # 09:00 and 10:00 touch the [09:30, 10:00) busy slot cleanly (half-open)
    assert [s.local_start.time() for s in slots] == [time(9, 0), time(10, 0), time(10, 30)]


@pytest.mark.django_db
def test_midnight_crossing_and_timezone_conversion():
    doc = _make_doctor(slot_length=30)
    # Extra session crossing midnight IST: 2026-12-07 23:00 IST to 2026-12-08 01:00 IST
    # In UTC: 2026-12-07 17:30 UTC to 19:30 UTC (same UTC date, two different IST dates!)
    create_schedule_exception(
        doctor=doc,
        start_dt=datetime(2026, 12, 7, 23, 0, tzinfo=IST),
        end_dt=datetime(2026, 12, 8, 1, 0, tzinfo=IST),
        exception_type=ExceptionType.EXTRA_SESSION,
        reason="Night duty",
        auto_approve=True,
    )
    now = datetime(2026, 12, 7, 10, 0, tzinfo=IST)

    day1_slots = generate_slots_for_date(doctor=doc, target_date=date(2026, 12, 7), now=now)
    assert [s.local_start.time() for s in day1_slots] == [time(23, 0), time(23, 30)]

    day2_slots = generate_slots_for_date(doctor=doc, target_date=date(2026, 12, 8), now=now)
    assert [s.local_start.time() for s in day2_slots] == [time(0, 0), time(0, 30)]


@pytest.mark.django_db
@override_settings(HOSPITAL_TIMEZONE="America/New_York")
def test_configurable_hospital_timezone():
    ny = ZoneInfo("America/New_York")
    doc = _make_doctor(email="ny@example.com", slot_length=60)
    target = date(2026, 12, 7)
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(11, 0))

    now = datetime(2026, 12, 6, 8, 0, tzinfo=ny)
    slots = generate_slots_for_date(doctor=doc, target_date=target, now=now)
    assert slots[0].local_start == datetime(2026, 12, 7, 9, 0, tzinfo=ny)
    # NY EST is UTC-5 in December -> 09:00 EST == 14:00 UTC
    assert slots[0].start_at == datetime(2026, 12, 7, 14, 0, tzinfo=UTC)


@pytest.mark.django_db
def test_inactive_doctor_or_department_returns_no_slots():
    doc_inactive = _make_doctor(email="inactdoc@example.com", is_active=False)
    add_weekly_schedule(doctor=doc_inactive, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
    assert generate_slots_for_date(doctor=doc_inactive, target_date=date(2026, 12, 7)) == []

    dept_inactive = _make_doctor(email="inactdept@example.com", dept_active=False)
    add_weekly_schedule(
        doctor=dept_inactive, weekday=0, start_time=time(9, 0), end_time=time(12, 0)
    )
    assert generate_slots_for_date(doctor=dept_inactive, target_date=date(2026, 12, 7)) == []
