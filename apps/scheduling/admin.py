"""Django admin registration for scheduling models."""

from django.contrib import admin

from .models import Holiday, ScheduleException, WeeklySchedule


@admin.register(WeeklySchedule)
class WeeklyScheduleAdmin(admin.ModelAdmin):
    list_display = ("doctor", "weekday", "start_time", "end_time")
    list_filter = ("weekday", "doctor__department")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(ScheduleException)
class ScheduleExceptionAdmin(admin.ModelAdmin):
    list_display = ("doctor", "type", "start_dt", "end_dt", "approval_status")
    list_filter = ("type", "approval_status")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(Holiday)
class HolidayAdmin(admin.ModelAdmin):
    list_display = ("date", "name")
    readonly_fields = ("id", "created_at", "updated_at")
