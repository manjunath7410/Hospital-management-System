"""Read selectors for scheduling, exceptions, and holidays."""

from django.db.models import QuerySet
from django.http import Http404

from apps.directory.models import DoctorProfile

from .models import ApprovalStatus, Holiday, ScheduleException, WeeklySchedule


def list_weekly_schedules_for_doctor(*, doctor: DoctorProfile) -> QuerySet[WeeklySchedule]:
    return WeeklySchedule.objects.filter(doctor=doctor).order_by("weekday", "start_time")


def get_weekly_schedule_for_doctor(*, schedule_id, doctor: DoctorProfile) -> WeeklySchedule:
    try:
        return WeeklySchedule.objects.get(id=schedule_id, doctor=doctor)
    except WeeklySchedule.DoesNotExist as exc:
        raise Http404("Schedule session not found.") from exc


def list_exceptions_for_doctor(*, doctor: DoctorProfile) -> QuerySet[ScheduleException]:
    return ScheduleException.objects.filter(doctor=doctor).select_related("reviewed_by")


def list_all_exceptions(*, status: str = "") -> QuerySet[ScheduleException]:
    qs = ScheduleException.objects.select_related(
        "doctor", "doctor__user", "doctor__department", "reviewed_by"
    ).order_by("-created_at")
    if status:
        qs = qs.filter(approval_status=status)
    return qs


def list_pending_exceptions() -> QuerySet[ScheduleException]:
    return list_all_exceptions(status=ApprovalStatus.PENDING)


def get_exception_by_uuid(*, exception_id) -> ScheduleException:
    try:
        return ScheduleException.objects.select_related("doctor", "doctor__user").get(
            id=exception_id
        )
    except ScheduleException.DoesNotExist as exc:
        raise Http404("Schedule exception not found.") from exc


def list_holidays() -> QuerySet[Holiday]:
    return Holiday.objects.order_by("date")


def get_holiday_by_uuid(*, holiday_id) -> Holiday:
    try:
        return Holiday.objects.get(id=holiday_id)
    except Holiday.DoesNotExist as exc:
        raise Http404("Holiday not found.") from exc
