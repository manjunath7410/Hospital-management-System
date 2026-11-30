"""Transactional notification outbox model."""

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class NotificationType(models.TextChoices):
    BOOKING_CONFIRMATION = "BOOKING_CONFIRMATION", "Booking confirmation"
    RESCHEDULE = "RESCHEDULE", "Reschedule confirmation"
    CANCELLATION = "CANCELLATION", "Cancellation notice"
    REMINDER_24H = "REMINDER_24H", "24-hour reminder"
    NEEDS_RESCHEDULE = "NEEDS_RESCHEDULE", "Reschedule required notice"


class NotificationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    SENT = "SENT", "Sent"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"


class NotificationOutbox(BaseModel):
    """Outbox row created inside the same DB transaction as appointment changes."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="notifications",
    )
    recipient_email = models.EmailField(blank=True)
    type = models.CharField(max_length=32, choices=NotificationType.choices, db_index=True)
    appointment = models.ForeignKey(
        "appointments.Appointment",
        on_delete=models.PROTECT,
        related_name="notifications",
    )
    dedupe_key = models.CharField(max_length=128, unique=True, db_index=True)
    scheduled_at = models.DateTimeField(db_index=True)
    status = models.CharField(
        max_length=16,
        choices=NotificationStatus.choices,
        default=NotificationStatus.PENDING,
        db_index=True,
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "notifications_outbox"
        ordering = ["scheduled_at"]

    def __str__(self) -> str:
        return f"{self.type} -> {self.recipient_email} ({self.status})"
