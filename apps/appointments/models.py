"""Appointment, AppointmentEvent, and ref_code counter models with ExclusionConstraints."""

import uuid

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeOperators
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Func, Q, Value

from apps.core.models import BaseModel
from apps.directory.models import DoctorProfile
from apps.patients.models import PatientProfile


class AppointmentStatus(models.TextChoices):
    SCHEDULED = "SCHEDULED", "Scheduled"
    CHECKED_IN = "CHECKED_IN", "Checked in"
    IN_CONSULTATION = "IN_CONSULTATION", "In consultation"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"
    NO_SHOW = "NO_SHOW", "No-show"


class BookingSource(models.TextChoices):
    ONLINE = "ONLINE", "Online"
    PHONE = "PHONE", "Phone"
    WALK_IN = "WALK_IN", "Walk-in"


class AppointmentRefCounter(models.Model):
    """Per-date counter locked with select_for_update() to generate readable ref codes."""

    date = models.DateField(primary_key=True)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "appointments_ref_counter"

    def __str__(self) -> str:
        return f"{self.date:%Y-%m-%d}: {self.last_number}"


class Appointment(BaseModel):
    """
    Core appointment booking record.

    Database invariants:
      - end_at > start_at
      - No overlapping non-cancelled appointments per doctor (tstzrange half-open)
      - No overlapping non-cancelled appointments per patient (tstzrange half-open)
    """

    ref_code = models.CharField(max_length=24, unique=True, db_index=True)
    patient = models.ForeignKey(
        PatientProfile,
        on_delete=models.PROTECT,
        related_name="appointments",
    )
    doctor = models.ForeignKey(
        DoctorProfile,
        on_delete=models.PROTECT,
        related_name="appointments",
    )
    start_at = models.DateTimeField(db_index=True)
    end_at = models.DateTimeField(db_index=True)
    status = models.CharField(
        max_length=24,
        choices=AppointmentStatus.choices,
        default=AppointmentStatus.SCHEDULED,
        db_index=True,
    )
    source = models.CharField(
        max_length=16,
        choices=BookingSource.choices,
        default=BookingSource.ONLINE,
        db_index=True,
    )
    reason = models.TextField(blank=True)
    needs_reschedule = models.BooleanField(default=False, db_index=True)
    fee_snapshot = models.DecimalField(max_digits=10, decimal_places=2)
    booked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="booked_appointments",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="cancelled_appointments",
    )
    cancellation_reason = models.TextField(blank=True)
    idempotency_key = models.CharField(max_length=64, null=True, blank=True, unique=True)

    class Meta:
        db_table = "appointments_appointment"
        ordering = ["start_at"]
        indexes = [
            models.Index(fields=["doctor", "start_at", "status"]),
            models.Index(fields=["patient", "start_at", "status"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_at__gt=F("start_at")),
                name="appointment_end_after_start",
            ),
            ExclusionConstraint(
                name="exclude_doctor_overlapping_appointments",
                expressions=[
                    ("doctor", RangeOperators.EQUAL),
                    (
                        Func(
                            F("start_at"),
                            F("end_at"),
                            Value("[)"),
                            function="tstzrange",
                            output_field=DateTimeRangeField(),
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
                condition=~Q(status=AppointmentStatus.CANCELLED),
            ),
            ExclusionConstraint(
                name="exclude_patient_overlapping_appointments",
                expressions=[
                    ("patient", RangeOperators.EQUAL),
                    (
                        Func(
                            F("start_at"),
                            F("end_at"),
                            Value("[)"),
                            function="tstzrange",
                            output_field=DateTimeRangeField(),
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
                condition=~Q(status=AppointmentStatus.CANCELLED),
            ),
        ]

    def __str__(self) -> str:
        return f"{self.ref_code} ({self.status})"


class EventAction(models.TextChoices):
    CREATED = "CREATED", "Created"
    RESCHEDULED = "RESCHEDULED", "Rescheduled"
    CHECKED_IN = "CHECKED_IN", "Checked in"
    STARTED = "STARTED", "Consultation started"
    COMPLETED = "COMPLETED", "Consultation completed"
    CANCELLED = "CANCELLED", "Cancelled"
    NO_SHOW = "NO_SHOW", "Marked no-show"
    FLAGGED_RESCHEDULE = "FLAGGED_RESCHEDULE", "Flagged needs reschedule"


class ImmutableEventQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise PermissionError("AppointmentEvent entries are append-only and cannot be updated.")

    def delete(self):
        raise PermissionError("AppointmentEvent entries are append-only and cannot be deleted.")


class ImmutableEventManager(models.Manager):
    def get_queryset(self):
        return ImmutableEventQuerySet(self.model, using=self._db)


class AppointmentEvent(models.Model):
    """Append-only history log of every change to an appointment."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    appointment = models.ForeignKey(
        Appointment,
        on_delete=models.PROTECT,
        related_name="events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="appointment_events",
    )
    action = models.CharField(max_length=32, choices=EventAction.choices, db_index=True)
    old_status = models.CharField(max_length=24, blank=True)
    new_status = models.CharField(max_length=24, blank=True)
    old_start_at = models.DateTimeField(null=True, blank=True)
    old_end_at = models.DateTimeField(null=True, blank=True)
    new_start_at = models.DateTimeField(null=True, blank=True)
    new_end_at = models.DateTimeField(null=True, blank=True)
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    objects = ImmutableEventManager()

    class Meta:
        db_table = "appointments_event"
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.appointment.ref_code}: {self.action}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError(
                "AppointmentEvent entries are append-only and cannot be modified."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AppointmentEvent entries are append-only and cannot be deleted.")
