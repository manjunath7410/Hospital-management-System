"""Read-only Django admin registration for VisitNote."""

from django.contrib import admin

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
