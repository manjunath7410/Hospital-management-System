"""Notification outbox services (enqueued inside appointment transactions)."""

import hashlib
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from apps.scheduling.slots import get_hospital_timezone

from .models import NotificationOutbox, NotificationStatus, NotificationType
from .senders import DEFAULT_NOTIFICATION_SENDER, BaseNotificationSender

TEMPLATE_MAP = {
    NotificationType.BOOKING_CONFIRMATION: (
        "notifications/email/booking_confirmation_subject.txt",
        "notifications/email/booking_confirmation_body.txt",
    ),
    NotificationType.RESCHEDULE: (
        "notifications/email/reschedule_subject.txt",
        "notifications/email/reschedule_body.txt",
    ),
    NotificationType.CANCELLATION: (
        "notifications/email/cancellation_subject.txt",
        "notifications/email/cancellation_body.txt",
    ),
    NotificationType.REMINDER_24H: (
        "notifications/email/reminder_24h_subject.txt",
        "notifications/email/reminder_24h_body.txt",
    ),
    NotificationType.NEEDS_RESCHEDULE: (
        "notifications/email/needs_reschedule_subject.txt",
        "notifications/email/needs_reschedule_body.txt",
    ),
}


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


def render_notification_message(outbox: NotificationOutbox) -> tuple[str, str]:
    """
    Render notification (subject, body) in hospital timezone.

    Strict privacy invariant: context contains NO diagnosis, prescription text, or visit reason.
    """
    subject_tpl, body_tpl = TEMPLATE_MAP[outbox.type]
    appt = outbox.appointment
    tz = get_hospital_timezone()
    local_start = appt.start_at.astimezone(tz)
    local_end = appt.end_at.astimezone(tz)
    context = {
        "patient_name": appt.patient.name,
        "ref_code": appt.ref_code,
        "doctor_name": appt.doctor.user.full_name,
        "department_name": appt.doctor.department.name,
        "local_start": local_start,
        "local_end": local_end,
        "timezone_name": str(getattr(settings, "HOSPITAL_TIMEZONE", "Asia/Kolkata")),
        "cancel_cutoff_hours": int(getattr(settings, "BOOKING_CANCEL_CUTOFF_HOURS", 2)),
    }
    with timezone.override(tz):
        subject = " ".join(render_to_string(subject_tpl, context).splitlines()).strip()
        body = render_to_string(body_tpl, context).strip()
    return subject, body


def process_pending_notifications(
    *,
    limit: int = 100,
    now=None,
    sender: BaseNotificationSender | None = None,
    max_attempts: int | None = None,
    base_backoff_seconds: int | None = None,
) -> dict[str, int]:
    """
    Deliver due PENDING outbox rows safely using select_for_update(skip_locked=True).

    Each row is processed in its own transaction so committed SENT rows are never duplicated
    on subsequent runs, and transient failures retry with exponential backoff up to max_attempts.
    """
    now_utc = now or timezone.now()
    active_sender = sender or DEFAULT_NOTIFICATION_SENDER
    attempts_limit = (
        max_attempts
        if max_attempts is not None
        else int(getattr(settings, "NOTIFICATION_MAX_ATTEMPTS", 5))
    )
    backoff_base = (
        base_backoff_seconds
        if base_backoff_seconds is not None
        else int(getattr(settings, "NOTIFICATION_RETRY_BASE_SECONDS", 60))
    )

    counts = {"processed": 0, "sent": 0, "retried": 0, "failed": 0, "cancelled": 0}
    seen_ids: list = []

    for _ in range(max(0, limit)):
        with transaction.atomic():
            row = (
                NotificationOutbox.objects.select_for_update(of=("self",), skip_locked=True)
                .select_related(
                    "appointment",
                    "appointment__patient",
                    "appointment__doctor",
                    "appointment__doctor__user",
                    "appointment__doctor__department",
                )
                .filter(status=NotificationStatus.PENDING, scheduled_at__lte=now_utc)
                .exclude(id__in=seen_ids)
                .order_by("scheduled_at", "id")
                .first()
            )
            if row is None:
                break

            seen_ids.append(row.id)
            counts["processed"] += 1

            if not row.recipient_email:
                row.status = NotificationStatus.CANCELLED
                row.last_error = "No recipient email address on file."
                row.save(update_fields=["status", "last_error", "updated_at"])
                counts["cancelled"] += 1
                continue

            try:
                subject, body = render_notification_message(row)
                active_sender.send(outbox=row, subject=subject, body=body)
            except Exception as exc:
                row.attempts += 1
                row.last_error = str(exc)[:500]
                if row.attempts >= attempts_limit:
                    row.status = NotificationStatus.FAILED
                    row.save(update_fields=["attempts", "last_error", "status", "updated_at"])
                    counts["failed"] += 1
                else:
                    delay = backoff_base * (2 ** (row.attempts - 1))
                    row.scheduled_at = now_utc + timedelta(seconds=delay)
                    row.save(update_fields=["attempts", "last_error", "scheduled_at", "updated_at"])
                    counts["retried"] += 1
            else:
                row.status = NotificationStatus.SENT
                row.attempts += 1
                row.sent_at = now_utc
                row.last_error = ""
                row.save(
                    update_fields=["status", "attempts", "sent_at", "last_error", "updated_at"]
                )
                counts["sent"] += 1

    return counts
