"""Scheduling models: WeeklySchedule, ScheduleException, and Holiday."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.core.models import BaseModel
from apps.directory.models import DoctorProfile


class Weekday(models.IntegerChoices):
    MONDAY = 0, "Monday"
    TUESDAY = 1, "Tuesday"
    WEDNESDAY = 2, "Wednesday"
    THURSDAY = 3, "Thursday"
    FRIDAY = 4, "Friday"
    SATURDAY = 5, "Saturday"
    SUNDAY = 6, "Sunday"


class WeeklySchedule(BaseModel):
    """Recurring weekly consultation session for a doctor. Multiple per day allowed; no overlaps."""

    doctor = models.ForeignKey(
        DoctorProfile,
        on_delete=models.PROTECT,
        related_name="weekly_schedules",
    )
    weekday = models.PositiveSmallIntegerField(choices=Weekday.choices, db_index=True)
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        db_table = "scheduling_weekly_schedule"
        ordering = ["weekday", "start_time"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")),
                name="weekly_schedule_end_after_start",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"{self.doctor} — {self.get_weekday_display()} "
            f"{self.start_time:%H:%M}-{self.end_time:%H:%M}"
        )


class ExceptionType(models.TextChoices):
    LEAVE = "LEAVE", "Leave"
    EXTRA_SESSION = "EXTRA_SESSION", "Extra session"


class ApprovalStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"


class ScheduleException(BaseModel):
    """Doctor leave or extra session overriding the weekly schedule."""

    doctor = models.ForeignKey(
        DoctorProfile,
        on_delete=models.PROTECT,
        related_name="schedule_exceptions",
    )
    start_dt = models.DateTimeField(db_index=True)
    end_dt = models.DateTimeField(db_index=True)
    type = models.CharField(max_length=20, choices=ExceptionType.choices, db_index=True)
    reason = models.TextField()
    approval_status = models.CharField(
        max_length=20,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING,
        db_index=True,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reviewed_schedule_exceptions",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "scheduling_exception"
        ordering = ["-start_dt"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_dt__gt=F("start_dt")),
                name="schedule_exception_end_after_start",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.doctor} — {self.get_type_display()} ({self.get_approval_status_display()})"


class Holiday(BaseModel):
    """Hospital-wide holiday on a calendar date in hospital timezone."""

    date = models.DateField(unique=True, db_index=True)
    name = models.CharField(max_length=120)

    class Meta:
        db_table = "scheduling_holiday"
        ordering = ["date"]

    def __str__(self) -> str:
        return f"{self.date:%Y-%m-%d} — {self.name}"
