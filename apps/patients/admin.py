"""Django admin registration for PatientProfile (view-focused for technical setup)."""

from django.contrib import admin

from .models import PatientProfile


@admin.register(PatientProfile)
class PatientProfileAdmin(admin.ModelAdmin):
    list_display = ("mrn", "name", "phone", "email", "is_active", "created_at")
    list_filter = ("is_active", "sex", "blood_group")
    search_fields = ("mrn", "name", "phone", "email")
    readonly_fields = ("id", "mrn", "created_at", "updated_at")
