"""Signal handlers for security auditing (e.g. django-axes lockouts)."""

from axes.signals import user_locked_out
from django.dispatch import receiver

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.utils import get_client_ip


@receiver(user_locked_out)
def audit_user_locked_out(sender, request, username, ip_address, **kwargs):
    """Record an AuditLog entry whenever django-axes locks out a login attempt."""
    log_audit_event(
        action=AuditAction.LOGIN_LOCKED,
        actor=None,
        object_type="User",
        object_id="",
        ip_address=ip_address or get_client_ip(request),
        metadata={"reason": "axes_failure_limit"},
    )
