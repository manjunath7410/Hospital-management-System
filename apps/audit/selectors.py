"""Read-only selectors for audit log inspection."""

from datetime import UTC, date, datetime, time, timedelta

from django.db.models import Q, QuerySet

from apps.scheduling.slots import get_hospital_timezone

from .models import AuditLog


def list_audit_logs(
    *,
    action: str = "",
    object_type: str = "",
    actor_query: str = "",
    start_date: date | None = None,
    end_date: date | None = None,
) -> QuerySet[AuditLog]:
    """Return audit logs ordered newest-first with optional filters and zero N+1."""
    qs = AuditLog.objects.select_related("actor").all()
    if action:
        qs = qs.filter(action=action)
    if object_type:
        qs = qs.filter(object_type__icontains=object_type.strip())
    if actor_query:
        term = actor_query.strip()
        qs = qs.filter(Q(actor__email__icontains=term) | Q(actor__full_name__icontains=term))
    tz = get_hospital_timezone()
    if start_date is not None:
        start_utc = datetime.combine(start_date, time.min, tzinfo=tz).astimezone(UTC)
        qs = qs.filter(timestamp__gte=start_utc)
    if end_date is not None:
        end_utc = (datetime.combine(end_date, time.min, tzinfo=tz) + timedelta(days=1)).astimezone(
            UTC
        )
        qs = qs.filter(timestamp__lt=end_utc)
    return qs
