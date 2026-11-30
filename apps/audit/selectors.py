"""Read-only selectors for audit log inspection."""

from django.db.models import QuerySet

from .models import AuditLog


def list_audit_logs(*, action: str = "", object_type: str = "") -> QuerySet[AuditLog]:
    """Return audit logs ordered newest-first with optional filters."""
    qs = AuditLog.objects.select_related("actor").all()
    if action:
        qs = qs.filter(action=action)
    if object_type:
        qs = qs.filter(object_type=object_type)
    return qs
