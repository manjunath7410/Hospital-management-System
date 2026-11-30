"""Write services for weekly schedules, exceptions (leave/extra), and holidays."""

from datetime import date, datetime, time

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.directory.models import DoctorProfile

from .models import ApprovalStatus, ExceptionType, Holiday, ScheduleException, WeeklySchedule


def add_weekly_schedule(
    *,
    doctor: DoctorProfile,
    weekday: int,
    start_time: time,
    end_time: time,
    actor=None,
    ip_address: str | None = None,
) -> WeeklySchedule:
    """Create a weekly session for a doctor after locking the doctor and checking overlaps."""
    if end_time <= start_time:
        raise ValidationError("End time must be after start time.")

    with transaction.atomic():
        locked_doctor = DoctorProfile.objects.select_for_update(of=("self",)).get(pk=doctor.pk)
        overlapping = WeeklySchedule.objects.filter(
            doctor=locked_doctor,
            weekday=weekday,
            start_time__lt=end_time,
            end_time__gt=start_time,
        ).exists()
        if overlapping:
            raise ValidationError("This session overlaps an existing session on that weekday.")

        schedule = WeeklySchedule.objects.create(
            doctor=locked_doctor,
            weekday=weekday,
            start_time=start_time,
            end_time=end_time,
        )
        log_audit_event(
            action=AuditAction.SCHEDULE_UPDATED,
            actor=actor,
            object_type="WeeklySchedule",
            object_id=str(schedule.id),
            ip_address=ip_address,
            metadata={"op": "add", "doctor_id": str(locked_doctor.id), "weekday": weekday},
        )
    return schedule


def remove_weekly_schedule(
    *,
    schedule: WeeklySchedule,
    actor=None,
    ip_address: str | None = None,
) -> list:
    """Remove a weekly session template and flag affected future appointments."""
    from apps.appointments.services import flag_affected_appointments_for_weekly_schedule_removal

    with transaction.atomic():
        doctor = DoctorProfile.objects.select_for_update(of=("self",)).get(pk=schedule.doctor_id)
        schedule_id = str(schedule.id)
        doctor_id = str(schedule.doctor_id)
        weekday = schedule.weekday
        start_time = schedule.start_time
        end_time = schedule.end_time
        schedule.delete()
        affected = flag_affected_appointments_for_weekly_schedule_removal(
            doctor=doctor,
            weekday=weekday,
            start_time=start_time,
            end_time=end_time,
            actor=actor,
        )
        log_audit_event(
            action=AuditAction.SCHEDULE_UPDATED,
            actor=actor,
            object_type="WeeklySchedule",
            object_id=schedule_id,
            ip_address=ip_address,
            metadata={
                "op": "remove",
                "doctor_id": doctor_id,
                "affected_appointments": len(affected),
            },
        )
    return affected


def create_schedule_exception(
    *,
    doctor: DoctorProfile,
    start_dt: datetime,
    end_dt: datetime,
    exception_type: str,
    reason: str,
    actor=None,
    auto_approve: bool = False,
    ip_address: str | None = None,
) -> ScheduleException:
    """Create a leave or extra-session ScheduleException."""
    from apps.appointments.services import flag_affected_appointments_for_range

    if end_dt <= start_dt:
        raise ValidationError("End date/time must be after start date/time.")
    if exception_type not in ExceptionType.values:
        raise ValidationError("Invalid schedule exception type.")

    status = ApprovalStatus.APPROVED if auto_approve else ApprovalStatus.PENDING
    with transaction.atomic():
        locked_doctor = DoctorProfile.objects.select_for_update(of=("self",)).get(pk=doctor.pk)
        exc = ScheduleException.objects.create(
            doctor=locked_doctor,
            start_dt=start_dt,
            end_dt=end_dt,
            type=exception_type,
            reason=reason.strip(),
            approval_status=status,
            reviewed_by=actor if auto_approve else None,
            reviewed_at=timezone.now() if auto_approve else None,
        )
        affected = []
        if auto_approve and exception_type == ExceptionType.LEAVE:
            affected = flag_affected_appointments_for_range(
                doctor=locked_doctor,
                start_dt=start_dt,
                end_dt=end_dt,
                actor=actor,
                reason=f"Doctor leave approved: {exc.reason}",
            )
        log_audit_event(
            action=AuditAction.EXCEPTION_REQUESTED,
            actor=actor,
            object_type="ScheduleException",
            object_id=str(exc.id),
            ip_address=ip_address,
            metadata={
                "type": exception_type,
                "status": status,
                "affected_appointments": len(affected),
            },
        )
    return exc


def review_schedule_exception(
    *,
    exception: ScheduleException,
    approve: bool,
    actor,
    ip_address: str | None = None,
) -> ScheduleException:
    """Approve or reject a pending ScheduleException, flagging impacted appointments on leave."""
    from apps.appointments.services import flag_affected_appointments_for_range

    new_status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
    with transaction.atomic():
        locked = (
            ScheduleException.objects.select_for_update(of=("self",))
            .select_related("doctor")
            .get(pk=exception.pk)
        )
        if locked.approval_status != ApprovalStatus.PENDING:
            raise ValidationError("Only pending schedule requests can be reviewed.")
        locked.approval_status = new_status
        locked.reviewed_by = actor
        locked.reviewed_at = timezone.now()
        locked.save(update_fields=["approval_status", "reviewed_by", "reviewed_at", "updated_at"])

        affected = []
        if approve and locked.type == ExceptionType.LEAVE:
            affected = flag_affected_appointments_for_range(
                doctor=locked.doctor,
                start_dt=locked.start_dt,
                end_dt=locked.end_dt,
                actor=actor,
                reason=f"Doctor leave approved: {locked.reason}",
            )

        log_audit_event(
            action=AuditAction.EXCEPTION_REVIEWED,
            actor=actor,
            object_type="ScheduleException",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={"status": new_status, "affected_appointments": len(affected)},
        )
    return locked


def create_holiday(
    *,
    holiday_date: date,
    name: str,
    actor=None,
    ip_address: str | None = None,
) -> Holiday:
    from apps.appointments.services import flag_affected_appointments_for_holiday

    with transaction.atomic():
        if Holiday.objects.filter(date=holiday_date).exists():
            raise ValidationError("A holiday is already configured for this date.")
        holiday = Holiday.objects.create(date=holiday_date, name=name.strip())
        affected = flag_affected_appointments_for_holiday(
            holiday_date=holiday_date,
            actor=actor,
            reason=f"Holiday: {holiday.name}",
        )
        log_audit_event(
            action=AuditAction.HOLIDAY_SAVED,
            actor=actor,
            object_type="Holiday",
            object_id=str(holiday.id),
            ip_address=ip_address,
            metadata={
                "op": "create",
                "date": holiday_date.isoformat(),
                "affected_appointments": len(affected),
            },
        )
    return holiday


def delete_holiday(
    *,
    holiday: Holiday,
    actor=None,
    ip_address: str | None = None,
) -> None:
    with transaction.atomic():
        holiday_id = str(holiday.id)
        h_date = holiday.date.isoformat()
        holiday.delete()
        log_audit_event(
            action=AuditAction.HOLIDAY_SAVED,
            actor=actor,
            object_type="Holiday",
            object_id=holiday_id,
            ip_address=ip_address,
            metadata={"op": "delete", "date": h_date},
        )
