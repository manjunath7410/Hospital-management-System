"""Thin authentication, registration, verification, and 2FA views."""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.ratelimit import rate_limit
from apps.core.utils import get_client_ip

from .forms import (
    EmailLoginForm,
    PasswordResetRequestForm,
    PatientRegistrationForm,
    StyledSetPasswordForm,
    TwoFactorCodeForm,
)
from .roles import is_staff_user
from .services import (
    authenticate_and_login,
    confirm_totp_enrollment,
    logout_user,
    register_patient,
    request_password_reset,
    resend_verification_email,
    start_totp_enrollment,
    verify_email_token,
    verify_totp_or_backup,
)


@rate_limit(
    scope="register",
    limit_setting="RATELIMIT_REGISTER_LIMIT",
    window_setting="RATELIMIT_REGISTER_WINDOW",
    methods=("POST",),
)
def register_view(request):
    if request.user.is_authenticated:
        return redirect("portal:dashboard")

    form = PatientRegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        register_patient(
            email=form.cleaned_data["email"],
            full_name=form.cleaned_data["full_name"],
            phone=form.cleaned_data["phone"],
            password=form.cleaned_data["password1"],
            request=request,
        )
        return redirect("accounts:register_pending")

    return render(request, "accounts/register.html", {"form": form})


@require_GET
def register_pending_view(request):
    return render(request, "accounts/register_pending.html")


@require_GET
def verify_email_view(request, uidb64: str, token: str):
    verified = verify_email_token(
        uidb64=uidb64,
        token=token,
        ip_address=get_client_ip(request),
    )
    return render(request, "accounts/verify_email_result.html", {"verified": verified})


@login_required
@require_POST
def resend_verification_view(request):
    sent = resend_verification_email(user=request.user, request=request)
    if sent:
        messages.success(request, "A new verification email has been sent.")
    else:
        messages.info(request, "Your email address is already verified.")
    return redirect("portal:dashboard")


def login_view(request):
    if request.user.is_authenticated:
        if is_staff_user(request.user):
            return redirect("staffportal:home")
        return redirect("portal:dashboard")

    if request.GET.get("timeout") == "1":
        messages.warning(request, "Your staff session timed out due to inactivity. Please sign in.")

    form = EmailLoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = authenticate_and_login(
            request=request,
            email=form.cleaned_data["email"],
            password=form.cleaned_data["password"],
        )
        if user is None:
            form.add_error(None, "Invalid email or password.")
        else:
            next_url = request.POST.get("next") or request.GET.get("next") or ""
            if is_staff_user(user):
                has_device = TOTPDevice.objects.filter(user=user, confirmed=True).exists()
                if not has_device:
                    return redirect("accounts:2fa_setup")
                if next_url and url_has_allowed_host_and_scheme(
                    next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
                ):
                    return redirect(f"{reverse_lazy('accounts:2fa_verify')}?next={next_url}")
                return redirect("accounts:2fa_verify")
            if next_url and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
            ):
                return redirect(next_url)
            return redirect("portal:dashboard")

    selected_portal = (request.GET.get("portal") or "all").strip().lower()
    if selected_portal == "staff":
        selected_portal = "admin"
    if selected_portal not in ("all", "patient", "admin"):
        selected_portal = "all"

    return render(
        request,
        "accounts/login.html",
        {
            "form": form,
            "next": request.GET.get("next", ""),
            "selected_portal": selected_portal,
        },
    )


@require_GET
def first_time_admin_signin_view(request):
    """Explain first-time Administration Portal sign-in, 2FA enrollment, and initial setup."""
    if request.user.is_authenticated:
        if is_staff_user(request.user):
            return redirect("staffportal:home")
        return redirect("portal:dashboard")
    return render(
        request,
        "accounts/first_time_admin.html",
        {"is_dev": bool(settings.DEBUG)},
    )


@require_POST
def logout_view(request):
    logout_user(request=request)
    messages.info(request, "You have been signed out.")
    return redirect("portal:home")


@rate_limit(
    scope="password_reset",
    limit_setting="RATELIMIT_RESET_LIMIT",
    window_setting="RATELIMIT_RESET_WINDOW",
    methods=("POST",),
)
def password_reset_view(request):
    form = PasswordResetRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        request_password_reset(email=form.cleaned_data["email"], request=request)
        return redirect("accounts:password_reset_done")
    return render(request, "accounts/password_reset_form.html", {"form": form})


@require_GET
def password_reset_done_view(request):
    return render(request, "accounts/password_reset_done.html")


class AuditedPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    form_class = StyledSetPasswordForm
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")

    def form_valid(self, form):
        response = super().form_valid(form)
        log_audit_event(
            action=AuditAction.PASSWORD_RESET_COMPLETED,
            actor=form.user,
            object_type="User",
            object_id=str(form.user.id),
            ip_address=get_client_ip(self.request),
        )
        return response


@require_GET
def password_reset_complete_view(request):
    return render(request, "accounts/password_reset_complete.html")


@login_required
def two_factor_setup_view(request):
    if not is_staff_user(request.user):
        raise PermissionDenied("Two-factor enrollment is only for staff accounts.")

    if TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
        return redirect("staffportal:home")

    if request.method == "POST":
        form = TwoFactorCodeForm(request.POST)
        if form.is_valid():
            backup_codes = confirm_totp_enrollment(
                request=request,
                user=request.user,
                token=form.cleaned_data["code"],
            )
            if backup_codes is not None:
                return render(
                    request,
                    "accounts/2fa_backup_codes.html",
                    {"backup_codes": backup_codes},
                )
            form.add_error("code", "Invalid verification code. Please try again.")
        # Reuse existing unconfirmed device secret/QR on error
        pending = TOTPDevice.objects.filter(user=request.user, confirmed=False).first()
        if pending is None:
            _, b32_secret, qr_data_uri = start_totp_enrollment(user=request.user)
        else:
            import base64
            import io

            import qrcode
            import qrcode.image.svg

            b32_secret = base64.b32encode(pending.bin_key).decode("ascii").rstrip("=")
            img = qrcode.make(pending.config_url, image_factory=qrcode.image.svg.SvgPathImage)
            buf = io.BytesIO()
            img.save(buf)
            qr_data_uri = (
                f"data:image/svg+xml;base64,{base64.b64encode(buf.getvalue()).decode('ascii')}"
            )
    else:
        _, b32_secret, qr_data_uri = start_totp_enrollment(user=request.user)
        form = TwoFactorCodeForm()

    return render(
        request,
        "accounts/2fa_setup.html",
        {"form": form, "b32_secret": b32_secret, "qr_data_uri": qr_data_uri},
    )


@login_required
def two_factor_verify_view(request):
    if not is_staff_user(request.user):
        raise PermissionDenied("Two-factor verification is only for staff accounts.")

    if not TOTPDevice.objects.filter(user=request.user, confirmed=True).exists():
        return redirect("accounts:2fa_setup")

    if request.user.is_verified():
        return redirect("staffportal:home")

    form = TwoFactorCodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if verify_totp_or_backup(
            request=request,
            user=request.user,
            token=form.cleaned_data["code"],
        ):
            next_url = request.POST.get("next") or request.GET.get("next") or ""
            if next_url and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
            ):
                return redirect(next_url)
            return redirect("staffportal:home")
        form.add_error("code", "Invalid verification or backup code.")

    return render(
        request,
        "accounts/2fa_verify.html",
        {"form": form, "next": request.GET.get("next", "")},
    )
