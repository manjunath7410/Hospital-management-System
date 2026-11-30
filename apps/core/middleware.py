"""Core middleware for activating the configured hospital display timezone."""

from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone


class HospitalTimezoneMiddleware:
    """Activate settings.HOSPITAL_TIMEZONE for template rendering while keeping UTC storage."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        tz_name = getattr(settings, "HOSPITAL_TIMEZONE", "Asia/Kolkata")
        timezone.activate(ZoneInfo(tz_name))
        try:
            return self.get_response(request)
        finally:
            timezone.deactivate()
