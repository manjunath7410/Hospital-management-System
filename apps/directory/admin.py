"""Django admin registration for Department and DoctorProfile."""

from django.contrib import admin

from .models import Department, DoctorProfile


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name",)
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(DoctorProfile)
class DoctorProfileAdmin(admin.ModelAdmin):
    list_display = (
        "registration_number",
        "user",
        "department",
        "consultation_fee",
        "slot_length_minutes",
        "accepts_online_booking",
        "is_active",
    )
    list_filter = ("is_active", "accepts_online_booking", "department")
    search_fields = ("registration_number", "user__full_name", "user__email")
    readonly_fields = ("id", "created_at", "updated_at")
