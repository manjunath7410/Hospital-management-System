"""Read-only Django admin registration for AuditLog."""

from django.contrib import admin

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "action", "actor", "object_type", "object_id", "ip_address")
    list_filter = ("action", "object_type")
    search_fields = ("object_id", "ip_address", "actor__email")
    readonly_fields = (
        "id",
        "timestamp",
        "actor",
        "action",
        "object_type",
        "object_id",
        "ip_address",
        "metadata",
    )
    ordering = ("-timestamp",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
