"""Django admin registration for NotificationOutbox."""

from django.contrib import admin

from .models import NotificationOutbox


@admin.register(NotificationOutbox)
class NotificationOutboxAdmin(admin.ModelAdmin):
    list_display = ("type", "recipient_email", "status", "scheduled_at", "attempts")
    list_filter = ("type", "status")
    readonly_fields = (
        "id",
        "recipient",
        "recipient_email",
        "type",
        "appointment",
        "dedupe_key",
        "scheduled_at",
        "status",
        "attempts",
        "last_error",
        "sent_at",
        "created_at",
        "updated_at",
    )
