"""Read selectors for appointments, slot availability, and scoped access."""

from datetime import UTC, date, datetime, time, timedelta

from django.db.models import Count, Q, QuerySet
from django.http import Http404
from django.utils import timezone

from apps.accounts.roles import ROLE_DOCTOR, ROLE_HOSPITAL_ADMIN, ROLE_RECEPTIONIST, user_has_role
from apps.directory.models import Department, DoctorProfile
from apps.patients.models import PatientProfile
from apps.scheduling.models import ApprovalStatus, ScheduleException
from apps.scheduling.slots import TimeSlot, generate_slots_for_date, get_hospital_timezone

from .models import Appointment, AppointmentStatus, BookingSource


def get_doctor_busy_intervals_for_date(
    *,
    doctor: DoctorProfile,
    target_date: date,
    exclude_appointment_id=None,
) -> list[tuple[datetime, datetime]]:
    """Return non-cancelled (start_at, end_at) intervals overlapping target_date (hospital TZ)."""
    tz = get_hospital_timezone()
    day_start_utc = datetime.combine(target_date, time.min, tzinfo=tz).astimezone(UTC)
    day_end_utc = (
        datetime.combine(target_date, time.min, tzinfo=tz) + timedelta(days=1)
    ).astimezone(UTC)
    qs = Appointment.objects.filter(
        doctor=doctor,
        start_at__lt=day_end_utc,
        end_at__gt=day_start_utc,
    ).exclude(status=AppointmentStatus.CANCELLED)
    if exclude_appointment_id is not None:
        qs = qs.exclude(pk=exclude_appointment_id)
    return list(qs.values_list("start_at", "end_at"))


def get_available_slots_for_doctor_and_date(
    *,
    doctor: DoctorProfile,
    target_date: date,
    now: datetime | None = None,
    mode: str = "online",
    require_online_booking: bool = True,
    exclude_appointment_id=None,
) -> list[TimeSlot]:
    """Compute real bookable slots excluding existing non-cancelled appointments."""
    busy = get_doctor_busy_intervals_for_date(
        doctor=doctor,
        target_date=target_date,
        exclude_appointment_id=exclude_appointment_id,
    )
    return generate_slots_for_date(
        doctor=doctor,
        target_date=target_date,
        now=now,
        mode=mode,
        busy_intervals=busy,
        require_online_booking=require_online_booking,
    )


def list_appointments_for_patient(*, patient, status_scope: str = "all") -> QuerySet[Appointment]:
    qs = (
        Appointment.objects.filter(patient=patient)
        .select_related("doctor", "doctor__user", "doctor__department", "patient")
        .prefetch_related("visit_note")
    )
    now_utc = timezone.now()
    if status_scope == "upcoming":
        return qs.filter(
            status__in=[
                AppointmentStatus.SCHEDULED,
                AppointmentStatus.CHECKED_IN,
                AppointmentStatus.IN_CONSULTATION,
            ],
            end_at__gt=now_utc,
        ).order_by("start_at")
    if status_scope == "past":
        return qs.exclude(
            status__in=[
                AppointmentStatus.SCHEDULED,
                AppointmentStatus.CHECKED_IN,
                AppointmentStatus.IN_CONSULTATION,
            ],
            end_at__gt=now_utc,
        ).order_by("-start_at")
    return qs.order_by("-start_at")


def get_appointment_for_patient(*, appointment_id, patient) -> Appointment:
    try:
        return (
            Appointment.objects.select_related(
                "doctor", "doctor__user", "doctor__department", "patient"
            )
            .prefetch_related("events")
            .get(id=appointment_id, patient=patient)
        )
    except Appointment.DoesNotExist as exc:
        raise Http404("Appointment not found.") from exc


def get_appointment_for_staff(*, appointment_id, actor) -> Appointment:
    qs = Appointment.objects.select_related(
        "doctor", "doctor__user", "doctor__department", "patient", "patient__user"
    )
    if user_has_role(actor, ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN):
        obj = qs.filter(id=appointment_id).first()
    elif user_has_role(actor, ROLE_DOCTOR):
        obj = qs.filter(id=appointment_id, doctor__user=actor).first()
    else:
        obj = None
    if obj is None:
        raise Http404("Appointment not found.")
    return obj


def list_needs_reschedule_appointments() -> QuerySet[Appointment]:
    return (
        Appointment.objects.filter(
            needs_reschedule=True,
            status=AppointmentStatus.SCHEDULED,
        )
        .select_related("patient", "patient__user", "doctor", "doctor__user", "doctor__department")
        .order_by("start_at")
    )


def list_reception_queue(
    *,
    target_date: date | None = None,
    doctor_id=None,
    status: str = "",
) -> QuerySet[Appointment]:
    """Return appointments for target_date (hospital TZ) for the reception queue."""
    tz = get_hospital_timezone()
    d = target_date or timezone.now().astimezone(tz).date()
    day_start_utc = datetime.combine(d, time.min, tzinfo=tz).astimezone(UTC)
    day_end_utc = (datetime.combine(d, time.min, tzinfo=tz) + timedelta(days=1)).astimezone(UTC)
    qs = (
        Appointment.objects.filter(start_at__gte=day_start_utc, start_at__lt=day_end_utc)
        .select_related("patient", "patient__user", "doctor", "doctor__user", "doctor__department")
        .order_by("start_at")
    )
    if doctor_id:
        qs = qs.filter(doctor_id=doctor_id)
    if status:
        qs = qs.filter(status=status)
    return qs


def list_doctor_appointments_for_date(
    *,
    doctor: DoctorProfile,
    target_date: date | None = None,
) -> QuerySet[Appointment]:
    """Return a single doctor's appointments for target_date (hospital TZ)."""
    tz = get_hospital_timezone()
    d = target_date or timezone.now().astimezone(tz).date()
    day_start_utc = datetime.combine(d, time.min, tzinfo=tz).astimezone(UTC)
    day_end_utc = (datetime.combine(d, time.min, tzinfo=tz) + timedelta(days=1)).astimezone(UTC)
    return (
        Appointment.objects.filter(
            doctor=doctor,
            start_at__gte=day_start_utc,
            start_at__lt=day_end_utc,
        )
        .select_related("patient", "patient__user", "visit_note")
        .order_by("start_at")
    )


def get_appointment_for_doctor(*, appointment_id, doctor: DoctorProfile) -> Appointment:
    try:
        return (
            Appointment.objects.select_related(
                "patient", "patient__user", "doctor", "doctor__user", "doctor__department"
            )
            .prefetch_related("events")
            .get(id=appointment_id, doctor=doctor)
        )
    except Appointment.DoesNotExist as exc:
        raise Http404("Appointment not found.") from exc


def get_admin_dashboard_summary() -> dict:
    """Return high-level hospital summary counts for today (hospital TZ)."""
    tz = get_hospital_timezone()
    today = timezone.now().astimezone(tz).date()
    day_start_utc = datetime.combine(today, time.min, tzinfo=tz).astimezone(UTC)
    day_end_utc = (datetime.combine(today, time.min, tzinfo=tz) + timedelta(days=1)).astimezone(UTC)

    today_counts = (
        Appointment.objects.filter(start_at__gte=day_start_utc, start_at__lt=day_end_utc)
        .values("status")
        .annotate(total=Count("id"))
    )
    by_status = {row["status"]: row["total"] for row in today_counts}
    return {
        "today": today,
        "today_total": sum(by_status.values()),
        "today_scheduled": by_status.get(AppointmentStatus.SCHEDULED, 0),
        "today_checked_in": by_status.get(AppointmentStatus.CHECKED_IN, 0),
        "today_in_consultation": by_status.get(AppointmentStatus.IN_CONSULTATION, 0),
        "today_completed": by_status.get(AppointmentStatus.COMPLETED, 0),
        "today_cancelled": by_status.get(AppointmentStatus.CANCELLED, 0),
        "today_noshow": by_status.get(AppointmentStatus.NO_SHOW, 0),
        "pending_leave_count": ScheduleException.objects.filter(
            approval_status=ApprovalStatus.PENDING
        ).count(),
        "needs_reschedule_count": Appointment.objects.filter(
            needs_reschedule=True,
            status=AppointmentStatus.SCHEDULED,
        ).count(),
        "active_doctors_count": DoctorProfile.objects.filter(is_active=True).count(),
        "active_departments_count": Department.objects.filter(is_active=True).count(),
        "active_patients_count": PatientProfile.objects.filter(is_active=True).count(),
    }


def build_appointment_report_queryset(
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    doctor_id=None,
    department_id=None,
    status: str = "",
    source: str = "",
) -> QuerySet[Appointment]:
    """Return filtered non-clinical Appointment queryset for operational reports."""
    tz = get_hospital_timezone()
    qs = Appointment.objects.select_related(
        "patient",
        "doctor",
        "doctor__user",
        "doctor__department",
    ).order_by("-start_at")

    if start_date is not None:
        start_utc = datetime.combine(start_date, time.min, tzinfo=tz).astimezone(UTC)
        qs = qs.filter(start_at__gte=start_utc)
    if end_date is not None:
        end_utc = (datetime.combine(end_date, time.min, tzinfo=tz) + timedelta(days=1)).astimezone(
            UTC
        )
        qs = qs.filter(start_at__lt=end_utc)
    if doctor_id:
        qs = qs.filter(doctor_id=doctor_id)
    if department_id:
        qs = qs.filter(doctor__department_id=department_id)
    if status:
        qs = qs.filter(status=status)
    if source:
        qs = qs.filter(source=source)
    return qs


def compute_appointment_report_metrics(qs: QuerySet[Appointment]) -> dict:
    """Compute counts, cancellation/no-show rates, and source breakdown via DB aggregation."""
    agg = qs.aggregate(
        total=Count("id"),
        scheduled=Count("id", filter=Q(status=AppointmentStatus.SCHEDULED)),
        checked_in=Count("id", filter=Q(status=AppointmentStatus.CHECKED_IN)),
        in_consultation=Count("id", filter=Q(status=AppointmentStatus.IN_CONSULTATION)),
        completed=Count("id", filter=Q(status=AppointmentStatus.COMPLETED)),
        cancelled=Count("id", filter=Q(status=AppointmentStatus.CANCELLED)),
        no_show=Count("id", filter=Q(status=AppointmentStatus.NO_SHOW)),
        source_online=Count("id", filter=Q(source=BookingSource.ONLINE)),
        source_phone=Count("id", filter=Q(source=BookingSource.PHONE)),
        source_walk_in=Count("id", filter=Q(source=BookingSource.WALK_IN)),
    )
    total = agg["total"] or 0
    cancellation_rate = round((agg["cancelled"] / total) * 100, 1) if total else 0.0
    noshow_rate = round((agg["no_show"] / total) * 100, 1) if total else 0.0
    return {
        **agg,
        "cancellation_rate": cancellation_rate,
        "noshow_rate": noshow_rate,
    }
