"""Security middleware for staff 2FA, idle timeout, and authenticated page caching."""

import time

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.utils import get_client_ip

from .roles import is_staff_user


class Staff2FAAndTimeoutMiddleware:
    """
    Enforce authentication, staff membership, 30-minute idle timeout,
    and TOTP 2FA verification on all /staff/ routes.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path_info.startswith("/staff/"):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())

            if not is_staff_user(request.user):
                raise PermissionDenied("Staff access required.")

            timeout_seconds = int(getattr(settings, "STAFF_SESSION_TIMEOUT_MINUTES", 30)) * 60
            now = int(time.time())
            last_activity = request.session.get("staff_last_activity")
            if last_activity is not None and (now - int(last_activity)) > timeout_seconds:
                actor = request.user
                log_audit_event(
                    action=AuditAction.SESSION_TIMED_OUT,
                    actor=actor,
                    object_type="User",
                    object_id=str(actor.id),
                    ip_address=get_client_ip(request),
                )
                logout(request)
                return redirect(f"{reverse('accounts:login')}?timeout=1")

            request.session["staff_last_activity"] = now

            has_device = TOTPDevice.objects.filter(user=request.user, confirmed=True).exists()
            if not has_device:
                return redirect("accounts:2fa_setup")
            if not request.user.is_verified():
                return redirect(f"{reverse('accounts:2fa_verify')}?next={request.get_full_path()}")

        return self.get_response(request)


class NoCacheAuthenticatedMiddleware:
    """Disable browser caching on all authenticated responses."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if hasattr(request, "user") and request.user.is_authenticated:
            response["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
            response["Pragma"] = "no-cache"
            response["Expires"] = "0"
        return response
