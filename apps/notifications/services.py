"""Notification outbox services (enqueued inside appointment transactions)."""

import hashlib
from datetime import timedelta

from django.utils import timezone

from .models import NotificationOutbox, NotificationStatus, NotificationType


def resolve_patient_notification_target(patient) -> tuple[object | None, str]:
    """Return (recipient_user_or_none, email) for a patient; empty email means no notification."""
    if patient.user_id and patient.user.email:
        return patient.user, patient.user.email
    if patient.email:
        return None, patient.email
    return None, ""


def build_dedupe_key(*parts: str) -> str:
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def enqueue_appointment_notification(
    *,
    appointment,
    notification_type: str,
    scheduled_at=None,
    event_key: str = "",
) -> NotificationOutbox | None:
    """
    Create a NotificationOutbox row if the patient has an email address.

    Must be called inside the caller's transaction.atomic().
    """
    recipient_user, recipient_email = resolve_patient_notification_target(appointment.patient)
    if not recipient_email:
        return None

    when = scheduled_at or timezone.now()
    dedupe_key = build_dedupe_key(
        str(appointment.id),
        notification_type,
        event_key or when.isoformat(),
    )
    outbox, _ = NotificationOutbox.objects.get_or_create(
        dedupe_key=dedupe_key,
        defaults={
            "recipient": recipient_user,
            "recipient_email": recipient_email,
            "type": notification_type,
            "appointment": appointment,
            "scheduled_at": when,
            "status": NotificationStatus.PENDING,
        },
    )
    return outbox


def cancel_pending_reminders(*, appointment) -> int:
    """Cancel any pending 24-hour reminder rows when an appointment changes or cancels."""
    return NotificationOutbox.objects.filter(
        appointment=appointment,
        type=NotificationType.REMINDER_24H,
        status=NotificationStatus.PENDING,
    ).update(status=NotificationStatus.CANCELLED)


def schedule_24h_reminder(*, appointment) -> NotificationOutbox | None:
    """Cancel old pending reminders and schedule a 24h reminder if still in the future."""
    cancel_pending_reminders(appointment=appointment)
    reminder_at = appointment.start_at - timedelta(hours=24)
    if reminder_at <= timezone.now():
        return None
    return enqueue_appointment_notification(
        appointment=appointment,
        notification_type=NotificationType.REMINDER_24H,
        scheduled_at=reminder_at,
        event_key=f"reminder:{appointment.start_at.isoformat()}",
    )
