"""Write-path service for the append-only audit log."""

from django.db import transaction

from .models import AuditLog


def log_audit_event(
    *,
    action: str,
    actor=None,
    object_type: str = "",
    object_id: str = "",
    ip_address: str | None = None,
    metadata: dict | None = None,
) -> AuditLog:
    """
    Create an immutable AuditLog record.

    Must never receive medical/clinical fields in metadata.
    """
    safe_actor = (
        actor if (actor is not None and getattr(actor, "is_authenticated", False)) else None
    )
    with transaction.atomic():
        return AuditLog.objects.create(
            actor=safe_actor,
            action=action,
            object_type=object_type,
            object_id=str(object_id) if object_id else "",
            ip_address=ip_address,
            metadata=metadata or {},
        )
