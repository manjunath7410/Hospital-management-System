"""
Core appointment booking, rescheduling, status workflow, and schedule-impact services.

All writes occur inside explicit transaction.atomic() blocks with consistent row locking:
  existing appointment (if modifying) -> doctor -> patient -> ref counter.
PostgreSQL ExclusionConstraints remain the unbypassable final guard against double booking.
"""

from datetime import UTC, date, datetime, time, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.roles import is_staff_user
from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.directory.models import DoctorProfile
from apps.notifications.models import NotificationType
from apps.notifications.services import (
    cancel_pending_reminders,
    enqueue_appointment_notification,
    schedule_24h_reminder,
)
from apps.patients.models import PatientProfile
from apps.records.models import VisitNote
from apps.scheduling.models import ApprovalStatus, ExceptionType, ScheduleException
from apps.scheduling.slots import generate_slots_for_date, get_hospital_timezone

from .exceptions import (
    BookingRuleViolation,
    InvalidStatusTransition,
    SlotUnavailableError,
)
from .models import (
    Appointment,
    AppointmentEvent,
    AppointmentRefCounter,
    AppointmentStatus,
    BookingSource,
    EventAction,
)
from .selectors import get_doctor_busy_intervals_for_date

ACTIVE_UPCOMING_STATUSES = (
    AppointmentStatus.SCHEDULED,
    AppointmentStatus.CHECKED_IN,
    AppointmentStatus.IN_CONSULTATION,
)

ALLOWED_TRANSITIONS = {
    AppointmentStatus.SCHEDULED: {
        AppointmentStatus.CHECKED_IN,
        AppointmentStatus.CANCELLED,
        AppointmentStatus.NO_SHOW,
    },
    AppointmentStatus.CHECKED_IN: {
        AppointmentStatus.IN_CONSULTATION,
        AppointmentStatus.CANCELLED,
    },
    AppointmentStatus.IN_CONSULTATION: {
        AppointmentStatus.COMPLETED,
    },
    AppointmentStatus.COMPLETED: set(),
    AppointmentStatus.CANCELLED: set(),
    AppointmentStatus.NO_SHOW: set(),
}


def _generate_ref_code(*, local_date: date) -> str:
    """Generate HMS-YYYYMMDD-NNNN safely inside an existing transaction.atomic()."""
    counter, _ = AppointmentRefCounter.objects.select_for_update(of=("self",)).get_or_create(
        date=local_date,
        defaults={"last_number": 0},
    )
    counter.last_number += 1
    counter.save(update_fields=["last_number"])
    return f"HMS-{local_date:%Y%m%d}-{counter.last_number:04d}"


def _day_bounds_utc(target_date: date) -> tuple[datetime, datetime]:
    tz = get_hospital_timezone()
    start_local = datetime.combine(target_date, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def _validate_slot_and_day_limit(
    *,
    doctor: DoctorProfile,
    patient: PatientProfile,
    start_utc: datetime,
    end_utc: datetime,
    source: str,
    now_utc: datetime,
    is_staff_actor: bool,
    override_limits: bool,
    exclude_appointment_id=None,
) -> tuple[bool, date]:
    """Validate slot eligibility against schedule + existing bookings and per-doctor daily limit."""
    tz = get_hospital_timezone()
    target_date = start_utc.astimezone(tz).date()
    busy = get_doctor_busy_intervals_for_date(
        doctor=doctor,
        target_date=target_date,
        exclude_appointment_id=exclude_appointment_id,
    )

    if source == BookingSource.WALK_IN or (is_staff_actor and override_limits):
        slot_mode = "staff_walkin"
    else:
        slot_mode = "online"

    require_online = source == BookingSource.ONLINE
    available_slots = generate_slots_for_date(
        doctor=doctor,
        target_date=target_date,
        now=now_utc,
        mode=slot_mode,
        busy_intervals=busy,
        require_online_booking=require_online,
    )
    slot_matches = any(s.start_at == start_utc and s.end_at == end_utc for s in available_slots)
    if not slot_matches:
        raise SlotUnavailableError(
            "This slot was just taken or is no longer available. Please choose another slot."
        )

    day_start_utc, day_end_utc = _day_bounds_utc(target_date)
    max_per_doc_day = int(getattr(settings, "BOOKING_MAX_PER_DOCTOR_PER_DAY", 1))
    same_day_qs = Appointment.objects.filter(
        patient=patient,
        doctor=doctor,
        start_at__gte=day_start_utc,
        start_at__lt=day_end_utc,
    ).exclude(status=AppointmentStatus.CANCELLED)
    if exclude_appointment_id is not None:
        same_day_qs = same_day_qs.exclude(pk=exclude_appointment_id)

    override_used = False
    if same_day_qs.count() >= max_per_doc_day:
        if is_staff_actor and override_limits:
            override_used = True
        else:
            raise BookingRuleViolation(
                "Only one non-cancelled appointment per patient, per doctor, per day is allowed."
            )

    return override_used, target_date


def book_appointment(
    *,
    patient: PatientProfile,
    doctor: DoctorProfile,
    start_at: datetime,
    source: str = BookingSource.ONLINE,
    reason: str = "",
    booked_by=None,
    override_limits: bool = False,
    override_reason: str = "",
    idempotency_key: str | None = None,
    now: datetime | None = None,
    ip_address: str | None = None,
) -> Appointment:
    """
    Create a new appointment atomically with strict row locking and DB constraint handling.
    """
    if source not in BookingSource.values:
        raise BookingRuleViolation("Invalid booking source.")

    now_utc = (now or timezone.now()).astimezone(UTC)
    start_utc = start_at.astimezone(UTC)
    is_staff_actor = bool(booked_by and is_staff_user(booked_by))

    if override_limits:
        if not is_staff_actor:
            raise BookingRuleViolation("Only authorized staff may override booking limits.")
        if not override_reason.strip():
            raise BookingRuleViolation("A reason is mandatory when overriding booking limits.")

    with transaction.atomic():
        # Fixed lock order: doctor -> patient
        locked_doctor = (
            DoctorProfile.objects.select_for_update(of=("self",))
            .select_related("department", "user")
            .get(pk=doctor.pk)
        )
        locked_patient = (
            PatientProfile.objects.select_for_update(of=("self",))
            .select_related("user")
            .get(pk=patient.pk)
        )

        if idempotency_key:
            existing = Appointment.objects.filter(idempotency_key=idempotency_key).first()
            if existing is not None:
                return existing

        if (
            not locked_doctor.is_active
            or not locked_doctor.department.is_active
            or not locked_doctor.user.is_active
        ):
            raise SlotUnavailableError("This doctor is not currently accepting appointments.")
        if not locked_patient.is_active:
            raise BookingRuleViolation("Inactive patient profiles cannot book appointments.")

        if source == BookingSource.ONLINE:
            if not locked_patient.user_id or not locked_patient.user.is_email_verified:
                raise BookingRuleViolation(
                    "Please verify your email address before booking an appointment online."
                )

        end_utc = start_utc + timedelta(minutes=locked_doctor.slot_length_minutes)
        override_used, target_date = _validate_slot_and_day_limit(
            doctor=locked_doctor,
            patient=locked_patient,
            start_utc=start_utc,
            end_utc=end_utc,
            source=source,
            now_utc=now_utc,
            is_staff_actor=is_staff_actor,
            override_limits=override_limits,
        )

        max_upcoming = int(getattr(settings, "BOOKING_MAX_UPCOMING", 3))
        upcoming_count = Appointment.objects.filter(
            patient=locked_patient,
            status__in=ACTIVE_UPCOMING_STATUSES,
            end_at__gt=now_utc,
        ).count()
        if upcoming_count >= max_upcoming:
            if is_staff_actor and override_limits:
                override_used = True
            else:
                raise BookingRuleViolation(
                    f"Patients may have at most {max_upcoming} upcoming appointments."
                )

        ref_code = _generate_ref_code(local_date=target_date)

        try:
            with transaction.atomic():
                appt = Appointment.objects.create(
                    ref_code=ref_code,
                    patient=locked_patient,
                    doctor=locked_doctor,
                    start_at=start_utc,
                    end_at=end_utc,
                    status=AppointmentStatus.SCHEDULED,
                    source=source,
                    reason=reason.strip(),
                    fee_snapshot=locked_doctor.consultation_fee,
                    booked_by=booked_by,
                    idempotency_key=idempotency_key or None,
                )
        except IntegrityError as exc:
            if idempotency_key:
                existing = Appointment.objects.filter(idempotency_key=idempotency_key).first()
                if existing is not None:
                    return existing
            raise SlotUnavailableError(
                "This slot was just taken. Please choose another available slot."
            ) from exc

        AppointmentEvent.objects.create(
            appointment=appt,
            actor=booked_by,
            action=EventAction.CREATED,
            old_status="",
            new_status=AppointmentStatus.SCHEDULED,
            new_start_at=start_utc,
            new_end_at=end_utc,
            reason=override_reason.strip() if override_used else "",
        )

        enqueue_appointment_notification(
            appointment=appt,
            notification_type=NotificationType.BOOKING_CONFIRMATION,
            scheduled_at=now_utc,
            event_key=f"created:{appt.id}",
        )
        schedule_24h_reminder(appointment=appt)

        if override_used:
            log_audit_event(
                action=AuditAction.STAFF_OVERRIDE,
                actor=booked_by,
                object_type="Appointment",
                object_id=str(appt.id),
                ip_address=ip_address,
                metadata={"type": "booking_limit_override", "reason": override_reason.strip()},
            )

    return appt


def reschedule_appointment(
    *,
    appointment: Appointment,
    new_start_at: datetime,
    actor,
    override_cutoff: bool = False,
    override_reason: str = "",
    now: datetime | None = None,
    ip_address: str | None = None,
) -> Appointment:
    """
    Atomically move a SCHEDULED appointment to a new slot.

    If the new slot or any rule fails, the transaction rolls back and the original
    appointment remains completely unchanged.
    """
    now_utc = (now or timezone.now()).astimezone(UTC)
    new_start_utc = new_start_at.astimezone(UTC)
    is_staff_actor = bool(actor and is_staff_user(actor))

    if override_cutoff:
        if not is_staff_actor:
            raise BookingRuleViolation("Only authorized staff may override reschedule cut-offs.")
        if not override_reason.strip():
            raise BookingRuleViolation("A reason is mandatory when overriding reschedule cut-offs.")

    with transaction.atomic():
        # Fixed lock order: appointment -> doctor -> patient
        locked_appt = Appointment.objects.select_for_update(of=("self",)).get(pk=appointment.pk)
        locked_doctor = (
            DoctorProfile.objects.select_for_update(of=("self",))
            .select_related("department", "user")
            .get(pk=locked_appt.doctor_id)
        )
        locked_patient = (
            PatientProfile.objects.select_for_update(of=("self",))
            .select_related("user")
            .get(pk=locked_appt.patient_id)
        )

        if locked_appt.status != AppointmentStatus.SCHEDULED:
            raise InvalidStatusTransition("Only scheduled appointments can be rescheduled.")

        cutoff_hours = int(getattr(settings, "BOOKING_CANCEL_CUTOFF_HOURS", 2))
        override_used = False
        if (locked_appt.start_at - now_utc) < timedelta(hours=cutoff_hours):
            if is_staff_actor and override_cutoff:
                override_used = True
            else:
                raise BookingRuleViolation(
                    f"Appointments cannot be rescheduled within {cutoff_hours} hours of start."
                )

        new_end_utc = new_start_utc + timedelta(minutes=locked_doctor.slot_length_minutes)
        limit_override_used, _ = _validate_slot_and_day_limit(
            doctor=locked_doctor,
            patient=locked_patient,
            start_utc=new_start_utc,
            end_utc=new_end_utc,
            source=locked_appt.source,
            now_utc=now_utc,
            is_staff_actor=is_staff_actor,
            override_limits=override_cutoff,
            exclude_appointment_id=locked_appt.id,
        )
        override_used = override_used or limit_override_used

        old_start = locked_appt.start_at
        old_end = locked_appt.end_at

        try:
            with transaction.atomic():
                locked_appt.start_at = new_start_utc
                locked_appt.end_at = new_end_utc
                locked_appt.needs_reschedule = False
                locked_appt.save(
                    update_fields=["start_at", "end_at", "needs_reschedule", "updated_at"]
                )
        except IntegrityError as exc:
            raise SlotUnavailableError(
                "This slot was just taken. Your original appointment remains unchanged."
            ) from exc

        AppointmentEvent.objects.create(
            appointment=locked_appt,
            actor=actor,
            action=EventAction.RESCHEDULED,
            old_status=AppointmentStatus.SCHEDULED,
            new_status=AppointmentStatus.SCHEDULED,
            old_start_at=old_start,
            old_end_at=old_end,
            new_start_at=new_start_utc,
            new_end_at=new_end_utc,
            reason=override_reason.strip() if override_used else "",
        )

        cancel_pending_reminders(appointment=locked_appt)
        enqueue_appointment_notification(
            appointment=locked_appt,
            notification_type=NotificationType.RESCHEDULE,
            scheduled_at=now_utc,
            event_key=f"reschedule:{new_start_utc.isoformat()}",
        )
        schedule_24h_reminder(appointment=locked_appt)

        if override_used:
            log_audit_event(
                action=AuditAction.STAFF_OVERRIDE,
                actor=actor,
                object_type="Appointment",
                object_id=str(locked_appt.id),
                ip_address=ip_address,
                metadata={"type": "reschedule_override", "reason": override_reason.strip()},
            )

    return locked_appt


def _assert_transition_allowed(current_status: str, target_status: str) -> None:
    allowed = ALLOWED_TRANSITIONS.get(current_status, set())
    if target_status not in allowed:
        raise InvalidStatusTransition(
            f"Cannot transition appointment from {current_status} to {target_status}."
        )


def checkin_appointment(
    *,
    appointment: Appointment,
    actor,
    now: datetime | None = None,
) -> Appointment:
    """Transition SCHEDULED -> CHECKED_IN on the appointment date only."""
    now_utc = (now or timezone.now()).astimezone(UTC)
    tz = get_hospital_timezone()

    with transaction.atomic():
        locked = Appointment.objects.select_for_update(of=("self",)).get(pk=appointment.pk)
        _assert_transition_allowed(locked.status, AppointmentStatus.CHECKED_IN)

        appt_local_date = locked.start_at.astimezone(tz).date()
        today_local_date = now_utc.astimezone(tz).date()
        if today_local_date != appt_local_date:
            raise BookingRuleViolation(
                "Check-in is allowed only on the scheduled appointment date."
            )

        old_status = locked.status
        locked.status = AppointmentStatus.CHECKED_IN
        locked.save(update_fields=["status", "updated_at"])
        AppointmentEvent.objects.create(
            appointment=locked,
            actor=actor,
            action=EventAction.CHECKED_IN,
            old_status=old_status,
            new_status=AppointmentStatus.CHECKED_IN,
        )
    return locked


def mark_noshow_appointment(
    *,
    appointment: Appointment,
    actor,
    now: datetime | None = None,
) -> Appointment:
    """Transition SCHEDULED -> NO_SHOW at least 15 minutes after start_at."""
    now_utc = (now or timezone.now()).astimezone(UTC)
    noshow_minutes = int(getattr(settings, "BOOKING_NOSHOW_AFTER_MINUTES", 15))

    with transaction.atomic():
        locked = Appointment.objects.select_for_update(of=("self",)).get(pk=appointment.pk)
        _assert_transition_allowed(locked.status, AppointmentStatus.NO_SHOW)

        if now_utc < locked.start_at + timedelta(minutes=noshow_minutes):
            raise BookingRuleViolation(
                f"No-show can only be marked {noshow_minutes} minutes or more after start time."
            )

        old_status = locked.status
        locked.status = AppointmentStatus.NO_SHOW
        locked.save(update_fields=["status", "updated_at"])
        AppointmentEvent.objects.create(
            appointment=locked,
            actor=actor,
            action=EventAction.NO_SHOW,
            old_status=old_status,
            new_status=AppointmentStatus.NO_SHOW,
        )
        cancel_pending_reminders(appointment=locked)
    return locked


def start_consultation(*, appointment: Appointment, actor) -> Appointment:
    """Transition CHECKED_IN -> IN_CONSULTATION (assigned doctor only)."""
    with transaction.atomic():
        locked = (
            Appointment.objects.select_for_update(of=("self",))
            .select_related("doctor")
            .get(pk=appointment.pk)
        )
        if locked.doctor.user_id != actor.id:
            raise InvalidStatusTransition("Only the assigned doctor may start this consultation.")
        _assert_transition_allowed(locked.status, AppointmentStatus.IN_CONSULTATION)

        old_status = locked.status
        locked.status = AppointmentStatus.IN_CONSULTATION
        locked.save(update_fields=["status", "updated_at"])
        AppointmentEvent.objects.create(
            appointment=locked,
            actor=actor,
            action=EventAction.STARTED,
            old_status=old_status,
            new_status=AppointmentStatus.IN_CONSULTATION,
        )
    return locked


def complete_consultation(*, appointment: Appointment, actor) -> Appointment:
    """Transition IN_CONSULTATION -> COMPLETED (requires a finalised VisitNote)."""
    with transaction.atomic():
        locked = (
            Appointment.objects.select_for_update(of=("self",))
            .select_related("doctor")
            .get(pk=appointment.pk)
        )
        if locked.doctor.user_id != actor.id:
            raise InvalidStatusTransition(
                "Only the assigned doctor may complete this consultation."
            )
        _assert_transition_allowed(locked.status, AppointmentStatus.COMPLETED)

        has_final_note = VisitNote.objects.filter(
            appointment=locked,
            finalised_at__isnull=False,
        ).exists()
        if not has_final_note:
            raise BookingRuleViolation(
                "A visit note must be finalised before completing the consultation."
            )

        old_status = locked.status
        locked.status = AppointmentStatus.COMPLETED
        locked.save(update_fields=["status", "updated_at"])
        AppointmentEvent.objects.create(
            appointment=locked,
            actor=actor,
            action=EventAction.COMPLETED,
            old_status=old_status,
            new_status=AppointmentStatus.COMPLETED,
        )
    return locked


def cancel_appointment(
    *,
    appointment: Appointment,
    actor,
    reason: str = "",
    override_cutoff: bool = False,
    override_reason: str = "",
    now: datetime | None = None,
    ip_address: str | None = None,
) -> Appointment:
    """Transition SCHEDULED | CHECKED_IN -> CANCELLED with cut-off and outbox handling."""
    now_utc = (now or timezone.now()).astimezone(UTC)
    is_staff_actor = bool(actor and is_staff_user(actor))

    if override_cutoff:
        if not is_staff_actor:
            raise BookingRuleViolation("Only authorized staff may override cancellation cut-offs.")
        if not override_reason.strip():
            raise BookingRuleViolation(
                "A reason is mandatory when overriding cancellation cut-offs."
            )

    with transaction.atomic():
        locked = (
            Appointment.objects.select_for_update(of=("self",))
            .select_related("patient", "patient__user")
            .get(pk=appointment.pk)
        )
        _assert_transition_allowed(locked.status, AppointmentStatus.CANCELLED)

        cutoff_hours = int(getattr(settings, "BOOKING_CANCEL_CUTOFF_HOURS", 2))
        override_used = False
        if not is_staff_actor or (locked.start_at - now_utc) < timedelta(hours=cutoff_hours):
            if (locked.start_at - now_utc) < timedelta(hours=cutoff_hours):
                if is_staff_actor and override_cutoff:
                    override_used = True
                elif not is_staff_actor:
                    raise BookingRuleViolation(
                        f"Appointments cannot be cancelled within {cutoff_hours} hours of start."
                    )
                else:
                    raise BookingRuleViolation(
                        "An override reason is required to cancel inside the cut-off window."
                    )

        old_status = locked.status
        locked.status = AppointmentStatus.CANCELLED
        locked.cancelled_by = actor
        locked.cancellation_reason = (reason or override_reason).strip()
        locked.save(update_fields=["status", "cancelled_by", "cancellation_reason", "updated_at"])

        AppointmentEvent.objects.create(
            appointment=locked,
            actor=actor,
            action=EventAction.CANCELLED,
            old_status=old_status,
            new_status=AppointmentStatus.CANCELLED,
            reason=locked.cancellation_reason,
        )

        cancel_pending_reminders(appointment=locked)
        enqueue_appointment_notification(
            appointment=locked,
            notification_type=NotificationType.CANCELLATION,
            scheduled_at=now_utc,
            event_key=f"cancelled:{locked.id}",
        )

        if override_used:
            log_audit_event(
                action=AuditAction.STAFF_OVERRIDE,
                actor=actor,
                object_type="Appointment",
                object_id=str(locked.id),
                ip_address=ip_address,
                metadata={"type": "cancel_cutoff_override", "reason": override_reason.strip()},
            )

    return locked


def _flag_appointments_queryset(qs, *, actor=None, reason: str = "") -> list[Appointment]:
    """Flag matched SCHEDULED appointments as needs_reschedule without moving/cancelling them."""
    flagged: list[Appointment] = []
    now_utc = timezone.now()
    for appt in qs.select_for_update(of=("self",)).select_related("patient", "patient__user"):
        if not appt.needs_reschedule:
            appt.needs_reschedule = True
            appt.save(update_fields=["needs_reschedule", "updated_at"])
        AppointmentEvent.objects.create(
            appointment=appt,
            actor=actor,
            action=EventAction.FLAGGED_RESCHEDULE,
            old_status=appt.status,
            new_status=appt.status,
            reason=reason,
        )
        enqueue_appointment_notification(
            appointment=appt,
            notification_type=NotificationType.NEEDS_RESCHEDULE,
            scheduled_at=now_utc,
            event_key=f"needs_reschedule:{appt.id}:{now_utc.isoformat()}",
        )
        flagged.append(appt)
    return flagged


def flag_affected_appointments_for_range(
    *,
    doctor: DoctorProfile,
    start_dt: datetime,
    end_dt: datetime,
    actor=None,
    reason: str = "Doctor schedule exception",
) -> list[Appointment]:
    """Flag SCHEDULED appointments overlapping [start_dt, end_dt) as needing reschedule."""
    with transaction.atomic():
        qs = Appointment.objects.filter(
            doctor=doctor,
            status=AppointmentStatus.SCHEDULED,
            start_at__lt=end_dt,
            end_at__gt=start_dt,
        )
        return _flag_appointments_queryset(qs, actor=actor, reason=reason)


def flag_affected_appointments_for_holiday(
    *,
    holiday_date: date,
    actor=None,
    reason: str = "Hospital holiday declared",
) -> list[Appointment]:
    """
    Flag SCHEDULED appointments on holiday_date unless covered by an approved extra session.
    """
    day_start_utc, day_end_utc = _day_bounds_utc(holiday_date)
    with transaction.atomic():
        candidates = list(
            Appointment.objects.select_for_update(of=("self",))
            .select_related("patient", "patient__user")
            .filter(
                status=AppointmentStatus.SCHEDULED,
                start_at__lt=day_end_utc,
                end_at__gt=day_start_utc,
            )
        )
        if not candidates:
            return []

        extra_sessions = list(
            ScheduleException.objects.filter(
                type=ExceptionType.EXTRA_SESSION,
                approval_status=ApprovalStatus.APPROVED,
                start_dt__lt=day_end_utc,
                end_dt__gt=day_start_utc,
            )
        )
        affected_ids = []
        for appt in candidates:
            covered = any(
                ex.doctor_id == appt.doctor_id
                and ex.start_dt <= appt.start_at
                and ex.end_dt >= appt.end_at
                for ex in extra_sessions
            )
            if not covered:
                affected_ids.append(appt.id)

        if not affected_ids:
            return []
        qs = Appointment.objects.filter(id__in=affected_ids)
        return _flag_appointments_queryset(qs, actor=actor, reason=reason)


def flag_affected_appointments_for_weekly_schedule_removal(
    *,
    doctor: DoctorProfile,
    weekday: int,
    start_time: time,
    end_time: time,
    actor=None,
    now: datetime | None = None,
) -> list[Appointment]:
    """Flag future SCHEDULED appointments affected by removing a weekly session."""
    now_utc = (now or timezone.now()).astimezone(UTC)
    tz = get_hospital_timezone()
    with transaction.atomic():
        candidates = list(
            Appointment.objects.select_for_update(of=("self",))
            .select_related("patient", "patient__user")
            .filter(
                doctor=doctor,
                status=AppointmentStatus.SCHEDULED,
                start_at__gte=now_utc,
            )
        )
        extra_sessions = list(
            ScheduleException.objects.filter(
                doctor=doctor,
                type=ExceptionType.EXTRA_SESSION,
                approval_status=ApprovalStatus.APPROVED,
                end_dt__gte=now_utc,
            )
        )
        affected_ids = []
        for appt in candidates:
            local_start = appt.start_at.astimezone(tz)
            local_end = appt.end_at.astimezone(tz)
            if local_start.weekday() != weekday:
                continue
            if local_start.time() < end_time and local_end.time() > start_time:
                covered = any(
                    ex.start_dt <= appt.start_at and ex.end_dt >= appt.end_at
                    for ex in extra_sessions
                )
                if not covered:
                    affected_ids.append(appt.id)

        if not affected_ids:
            return []
        qs = Appointment.objects.filter(id__in=affected_ids)
        return _flag_appointments_queryset(
            qs,
            actor=actor,
            reason="Weekly schedule session removed",
        )


def record_report_export_audit(
    *,
    actor,
    row_count: int,
    filters: dict[str, str],
    ip_address: str | None = None,
) -> None:
    """Write an AuditLog entry whenever an admin exports appointment report CSV."""
    with transaction.atomic():
        log_audit_event(
            action=AuditAction.DATA_EXPORTED,
            actor=actor,
            object_type="AppointmentReportCSV",
            object_id="appointments-report",
            ip_address=ip_address,
            metadata={
                "row_count": row_count,
                "filters": {k: v for k, v in filters.items() if v},
            },
        )
