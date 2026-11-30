"""Read-only Django admin registration for Appointment and AppointmentEvent."""

from django.contrib import admin

from .models import Appointment, AppointmentEvent


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display = (
        "ref_code",
        "patient",
        "doctor",
        "start_at",
        "status",
        "source",
        "needs_reschedule",
    )
    list_filter = ("status", "source", "needs_reschedule")
    search_fields = ("ref_code", "patient__mrn", "patient__name", "doctor__user__full_name")
    readonly_fields = (
        "id",
        "ref_code",
        "patient",
        "doctor",
        "start_at",
        "end_at",
        "status",
        "source",
        "reason",
        "needs_reschedule",
        "fee_snapshot",
        "booked_by",
        "cancelled_by",
        "cancellation_reason",
        "idempotency_key",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AppointmentEvent)
class AppointmentEventAdmin(admin.ModelAdmin):
    list_display = ("appointment", "action", "actor", "old_status", "new_status", "created_at")
    list_filter = ("action",)
    readonly_fields = (
        "id",
        "appointment",
        "actor",
        "action",
        "old_status",
        "new_status",
        "old_start_at",
        "old_end_at",
        "new_start_at",
        "new_end_at",
        "reason",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
