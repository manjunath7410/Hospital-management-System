"""
On-demand slot generation engine.

All time calculations use half-open [start, end) intervals in UTC and convert
to/from the configured HOSPITAL_TIMEZONE for calendar dates and display.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from apps.directory.models import DoctorProfile

from .models import ApprovalStatus, ExceptionType, Holiday, ScheduleException, WeeklySchedule


@dataclass(frozen=True)
class TimeSlot:
    """Represents one bookable half-open [start_at, end_at) slot."""

    start_at: datetime
    end_at: datetime
    local_start: datetime
    local_end: datetime


def _merge_intervals(
    intervals: Iterable[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Merge overlapping or adjacent half-open [start, end) intervals."""
    sorted_iv = sorted((s, e) for s, e in intervals if s < e)
    if not sorted_iv:
        return []
    merged: list[tuple[datetime, datetime]] = [sorted_iv[0]]
    for start, end in sorted_iv[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    return merged


def _subtract_intervals(
    base_intervals: list[tuple[datetime, datetime]],
    cutouts: Iterable[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Subtract half-open cutout intervals from sorted disjoint base intervals."""
    result = list(base_intervals)
    for cut_start, cut_end in cutouts:
        if cut_start >= cut_end:
            continue
        next_result: list[tuple[datetime, datetime]] = []
        for b_start, b_end in result:
            if cut_end <= b_start or cut_start >= b_end:
                next_result.append((b_start, b_end))
            else:
                if b_start < cut_start:
                    next_result.append((b_start, cut_start))
                if cut_end < b_end:
                    next_result.append((cut_end, b_end))
        result = next_result
    return result


def get_hospital_timezone() -> ZoneInfo:
    return ZoneInfo(getattr(settings, "HOSPITAL_TIMEZONE", "Asia/Kolkata"))


def generate_slots_for_date(
    *,
    doctor: DoctorProfile,
    target_date: date,
    now: datetime | None = None,
    mode: str = "online",
    busy_intervals: Iterable[tuple[datetime, datetime]] = (),
    require_online_booking: bool = True,
) -> list[TimeSlot]:
    """
    Generate available slots for a doctor on a given calendar date (in hospital timezone).

    mode:
      - "online": enforces lead time and max window settings, and requires
                  doctor.accepts_online_booking=True when require_online_booking=True.
      - "staff_walkin": allows slots with end_at > now (including the slot currently in progress),
                        ignoring lead time and online booking toggle.
    """
    if mode not in ("online", "staff_walkin"):
        raise ValueError(f"Unsupported slot mode: {mode}")

    if not doctor.is_active or not doctor.department.is_active or not doctor.user.is_active:
        return []

    if mode == "online" and require_online_booking and not doctor.accepts_online_booking:
        return []

    tz = get_hospital_timezone()
    now_utc = (now or timezone.now()).astimezone(UTC)

    day_start_local = datetime.combine(target_date, time.min, tzinfo=tz)
    day_end_local = day_start_local + timedelta(days=1)
    day_start_utc = day_start_local.astimezone(UTC)
    day_end_utc = day_end_local.astimezone(UTC)

    is_holiday = Holiday.objects.filter(date=target_date).exists()

    raw_sessions: list[tuple[datetime, datetime]] = []
    if not is_holiday:
        weekly_rows = WeeklySchedule.objects.filter(
            doctor=doctor,
            weekday=target_date.weekday(),
        ).order_by("start_time")
        for row in weekly_rows:
            s_local = datetime.combine(target_date, row.start_time, tzinfo=tz)
            e_local = datetime.combine(target_date, row.end_time, tzinfo=tz)
            raw_sessions.append((s_local.astimezone(UTC), e_local.astimezone(UTC)))

    # Approved extra sessions apply even on holidays
    extra_rows = ScheduleException.objects.filter(
        doctor=doctor,
        type=ExceptionType.EXTRA_SESSION,
        approval_status=ApprovalStatus.APPROVED,
        start_dt__lt=day_end_utc,
        end_dt__gt=day_start_utc,
    )
    for ex in extra_rows:
        clipped_start = max(ex.start_dt.astimezone(UTC), day_start_utc)
        clipped_end = min(ex.end_dt.astimezone(UTC), day_end_utc)
        if clipped_start < clipped_end:
            raw_sessions.append((clipped_start, clipped_end))

    merged_sessions = _merge_intervals(raw_sessions)
    if not merged_sessions:
        return []

    leave_rows = ScheduleException.objects.filter(
        doctor=doctor,
        type=ExceptionType.LEAVE,
        approval_status=ApprovalStatus.APPROVED,
        start_dt__lt=day_end_utc,
        end_dt__gt=day_start_utc,
    )
    leave_intervals = [
        (lv.start_dt.astimezone(UTC), lv.end_dt.astimezone(UTC)) for lv in leave_rows
    ]
    open_intervals = _subtract_intervals(merged_sessions, leave_intervals)

    busy_utc = [
        (b_start.astimezone(UTC), b_end.astimezone(UTC)) for b_start, b_end in busy_intervals
    ]
    slot_delta = timedelta(minutes=doctor.slot_length_minutes)

    min_lead_minutes = int(getattr(settings, "BOOKING_MIN_LEAD_HOURS", 1)) * 60
    min_online_start = now_utc + timedelta(minutes=min_lead_minutes)
    max_days = int(getattr(settings, "BOOKING_MAX_DAYS_AHEAD", 60))
    max_online_start = now_utc + timedelta(days=max_days)

    slots: list[TimeSlot] = []
    for iv_start, iv_end in open_intervals:
        cursor = iv_start
        while cursor + slot_delta <= iv_end:
            slot_end = cursor + slot_delta
            overlaps_busy = any(
                cursor < b_end and slot_end > b_start for b_start, b_end in busy_utc
            )
            if not overlaps_busy:
                if mode == "online":
                    eligible = min_online_start <= cursor <= max_online_start
                else:
                    eligible = slot_end > now_utc
                if eligible:
                    slots.append(
                        TimeSlot(
                            start_at=cursor,
                            end_at=slot_end,
                            local_start=cursor.astimezone(tz),
                            local_end=slot_end.astimezone(tz),
                        )
                    )
            cursor = slot_end

    return slots
