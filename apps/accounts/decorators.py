"""Server-side role and 2FA authorization decorators."""

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django_otp.plugins.otp_totp.models import TOTPDevice

from .roles import ROLE_PATIENT, is_staff_user, user_has_role


def role_required(*roles: str):
    """
    Require an authenticated active user in one of the specified Django Groups.

    Deny by default: authenticated users without the role receive 403 Forbidden.
    """

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not user_has_role(request.user, *roles):
                raise PermissionDenied("You do not have permission to access this page.")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


def patient_required(view_func):
    """Shortcut decorator for views accessible only to patients."""
    return role_required(ROLE_PATIENT)(view_func)


def staff_2fa_required(view_func):
    """
    Require an authenticated staff user with confirmed TOTP 2FA verified in this session.
    """

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not is_staff_user(request.user):
            raise PermissionDenied("Staff access required.")
        has_device = TOTPDevice.objects.filter(user=request.user, confirmed=True).exists()
        if not has_device:
            return redirect("accounts:2fa_setup")
        if not request.user.is_verified():
            return redirect("accounts:2fa_verify")
        return view_func(request, *args, **kwargs)

    return _wrapped
