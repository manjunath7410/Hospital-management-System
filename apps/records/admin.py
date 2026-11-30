"""Read-only Django admin registration for VisitNote (superuser access audited)."""

from django.contrib import admin

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.utils import get_client_ip

from .models import VisitNote


@admin.register(VisitNote)
class VisitNoteAdmin(admin.ModelAdmin):
    list_display = ("appointment", "finalised_at", "created_at")
    readonly_fields = (
        "id",
        "appointment",
        "symptoms",
        "diagnosis",
        "clinical_notes",
        "advice",
        "follow_up_date",
        "finalised_at",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def change_view(self, request, object_id, form_url="", extra_context=None):
        if request.user.is_authenticated and request.user.is_superuser:
            log_audit_event(
                action=AuditAction.VISIT_NOTE_VIEWED,
                actor=request.user,
                object_type="VisitNote",
                object_id=str(object_id),
                ip_address=get_client_ip(request),
                metadata={"via": "django_admin_superuser"},
            )
        return super().change_view(
            request, object_id, form_url=form_url, extra_context=extra_context
        )
