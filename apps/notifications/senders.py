"""Notification delivery adapter interface and email backend."""

from abc import ABC, abstractmethod

from django.conf import settings
from django.core.mail import send_mail

from .models import NotificationOutbox


class BaseNotificationSender(ABC):
    """Channel-agnostic notification sender interface (email now, extensible for SMS later)."""

    @abstractmethod
    def send(self, *, outbox: NotificationOutbox, subject: str, body: str) -> None:
        """Deliver a single notification or raise an exception on failure."""


class EmailNotificationSender(BaseNotificationSender):
    """Send notifications via Django's configured EMAIL_BACKEND."""

    def send(self, *, outbox: NotificationOutbox, subject: str, body: str) -> None:
        from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@hms.local")
        send_mail(
            subject=subject.strip(),
            message=body,
            from_email=from_email,
            recipient_list=[outbox.recipient_email],
            fail_silently=False,
        )


DEFAULT_NOTIFICATION_SENDER = EmailNotificationSender()
