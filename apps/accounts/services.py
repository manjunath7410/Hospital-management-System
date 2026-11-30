"""Business services for authentication, registration, verification, roles, and 2FA."""

import base64
import io
import secrets
import time

import qrcode
import qrcode.image.svg
from django.conf import settings
from django.contrib.auth import (
    authenticate,
    get_user_model,
    login,
    logout,
    update_session_auth_hash,
)
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.models import Group
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django_otp import login as otp_login
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.utils import get_client_ip
from apps.patients.services import create_patient_profile

from .roles import ROLE_PATIENT, STAFF_ROLES
from .tokens import email_verification_token

User = get_user_model()


def _send_verification_email(*, user, request=None) -> None:
    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = email_verification_token.make_token(user)
    path = reverse("accounts:verify_email", kwargs={"uidb64": uidb64, "token": token})
    verify_url = request.build_absolute_uri(path) if request is not None else path
    body = render_to_string(
        "accounts/emails/verify_email.txt",
        {"user": user, "verify_url": verify_url},
    )
    send_mail(
        subject="Verify your Hospital Management System account",
        message=body,
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "HMS <noreply@example.com>"),
        recipient_list=[user.email],
        fail_silently=False,
    )


def register_patient(
    *,
    email: str,
    full_name: str,
    phone: str,
    password: str,
    request=None,
) -> tuple[User | None, bool]:
    """
    Register a new online patient account + PatientProfile.

    Returns (user_or_none, created).
    Never exposes whether the email is already registered to the HTTP caller.
    """
    normalized_email = email.strip().lower()
    ip_address = get_client_ip(request)

    existing = User.objects.filter(email=normalized_email).first()
    if existing is not None:
        # Send an informational notice to the existing owner without leaking via HTTP response.
        send_mail(
            subject="Hospital Management System — Account Sign-In Notice",
            message=render_to_string("accounts/emails/existing_account_notice.txt"),
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "HMS <noreply@example.com>"),
            recipient_list=[existing.email],
            fail_silently=True,
        )
        return None, False

    with transaction.atomic():
        user = User.objects.create_user(
            email=normalized_email,
            password=password,
            full_name=full_name.strip(),
            phone=phone.strip(),
        )
        patient_group, _ = Group.objects.get_or_create(name=ROLE_PATIENT)
        user.groups.add(patient_group)

        create_patient_profile(
            name=user.full_name,
            phone=user.phone,
            email=user.email,
            user=user,
            actor=user,
            ip_address=ip_address,
        )

        log_audit_event(
            action=AuditAction.USER_REGISTERED,
            actor=user,
            object_type="User",
            object_id=str(user.id),
            ip_address=ip_address,
        )

    _send_verification_email(user=user, request=request)
    return user, True


def resend_verification_email(*, user, request=None) -> bool:
    """Resend an email verification link if the user is not yet verified."""
    if user.is_email_verified:
        return False
    _send_verification_email(user=user, request=request)
    log_audit_event(
        action=AuditAction.VERIFICATION_RESENT,
        actor=user,
        object_type="User",
        object_id=str(user.id),
        ip_address=get_client_ip(request),
    )
    return True


def verify_email_token(*, uidb64: str, token: str, ip_address: str | None = None) -> bool:
    """Verify an email verification link and stamp email_verified_at."""
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid, is_active=True)
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        return False

    if not email_verification_token.check_token(user, token):
        return False

    with transaction.atomic():
        locked_user = User.objects.select_for_update().get(pk=user.pk)
        if not locked_user.is_email_verified:
            locked_user.mark_email_verified()
            log_audit_event(
                action=AuditAction.EMAIL_VERIFIED,
                actor=locked_user,
                object_type="User",
                object_id=str(locked_user.id),
                ip_address=ip_address,
            )
    return True


def authenticate_and_login(*, request, email: str, password: str) -> User | None:
    """Authenticate a user by email (case-insensitive), log in, and record audit entry."""
    normalized_email = email.strip().lower()
    ip_address = get_client_ip(request)
    user = authenticate(request=request, username=normalized_email, password=password)
    if user is None:
        log_audit_event(
            action=AuditAction.LOGIN_FAILED,
            actor=None,
            object_type="User",
            object_id="",
            ip_address=ip_address,
            metadata={"reason": "invalid_credentials"},
        )
        return None

    login(request, user)
    if user.groups.filter(name__in=STAFF_ROLES).exists():
        request.session["staff_last_activity"] = int(time.time())
    log_audit_event(
        action=AuditAction.LOGIN_SUCCESS,
        actor=user,
        object_type="User",
        object_id=str(user.id),
        ip_address=ip_address,
    )
    return user


def logout_user(*, request) -> None:
    """Log out the current user and write an audit log entry."""
    actor = request.user if request.user.is_authenticated else None
    ip_address = get_client_ip(request)
    if actor is not None:
        log_audit_event(
            action=AuditAction.LOGOUT,
            actor=actor,
            object_type="User",
            object_id=str(actor.id),
            ip_address=ip_address,
        )
    logout(request)


def request_password_reset(*, email: str, request=None) -> None:
    """Trigger Django's password reset email without disclosing account existence."""
    normalized_email = email.strip().lower()
    form = PasswordResetForm(data={"email": normalized_email})
    if form.is_valid():
        form.save(
            request=request,
            use_https=request.is_secure() if request is not None else False,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "HMS <noreply@example.com>"),
            email_template_name="accounts/emails/password_reset_email.txt",
            subject_template_name="accounts/emails/password_reset_subject.txt",
        )
        matching_user = User.objects.filter(email=normalized_email, is_active=True).first()
        if matching_user is not None:
            log_audit_event(
                action=AuditAction.PASSWORD_RESET_REQUESTED,
                actor=matching_user,
                object_type="User",
                object_id=str(matching_user.id),
                ip_address=get_client_ip(request),
            )


def change_user_password(*, user, new_password: str, request=None) -> None:
    """Update a user's password, preserve session if logged in, and audit."""
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        locked.set_password(new_password)
        locked.save(update_fields=["password", "updated_at"])
        log_audit_event(
            action=AuditAction.PASSWORD_CHANGED,
            actor=locked,
            object_type="User",
            object_id=str(locked.id),
            ip_address=get_client_ip(request),
        )
    if request is not None and request.user.is_authenticated and request.user.pk == user.pk:
        update_session_auth_hash(request, locked)


def assign_user_roles(*, target_user, role_names: list[str], actor, ip_address: str | None = None):
    """Assign Django role groups to a user, update is_staff, and audit."""
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=target_user.pk)
        groups = list(Group.objects.filter(name__in=role_names))
        locked.groups.set(groups)
        locked.is_staff = any(name in STAFF_ROLES for name in role_names)
        locked.save(update_fields=["is_staff", "updated_at"])
        log_audit_event(
            action=AuditAction.ROLE_CHANGED,
            actor=actor,
            object_type="User",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={"roles": sorted(g.name for g in groups)},
        )
    return locked


def start_totp_enrollment(*, user) -> tuple[TOTPDevice, str, str]:
    """
    Create or retrieve an unconfirmed TOTPDevice and build a base32 secret + inline SVG QR URI.
    """
    with transaction.atomic():
        TOTPDevice.objects.filter(user=user, confirmed=False).delete()
        device = TOTPDevice.objects.create(
            user=user,
            name="default",
            confirmed=False,
        )
    b32_secret = base64.b32encode(device.bin_key).decode("ascii").rstrip("=")
    otpauth_url = device.config_url
    img = qrcode.make(otpauth_url, image_factory=qrcode.image.svg.SvgPathImage)
    buf = io.BytesIO()
    img.save(buf)
    svg_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    qr_data_uri = f"data:image/svg+xml;base64,{svg_b64}"
    return device, b32_secret, qr_data_uri


def confirm_totp_enrollment(*, request, user, token: str) -> list[str] | None:
    """Confirm the user's pending TOTP device and generate static backup codes."""
    device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
    if device is None or not device.verify_token(token.strip()):
        log_audit_event(
            action=AuditAction.TWO_FACTOR_FAILED,
            actor=user,
            object_type="User",
            object_id=str(user.id),
            ip_address=get_client_ip(request),
            metadata={"stage": "enrollment"},
        )
        return None

    backup_codes: list[str] = []
    with transaction.atomic():
        device.confirmed = True
        device.save(update_fields=["confirmed"])

        StaticDevice.objects.filter(user=user).delete()
        static_device = StaticDevice.objects.create(user=user, name="backup", confirmed=True)
        for _ in range(8):
            code = f"{secrets.token_hex(2)}-{secrets.token_hex(2)}".upper()
            backup_codes.append(code)
            StaticToken.objects.create(device=static_device, token=code)

        log_audit_event(
            action=AuditAction.TWO_FACTOR_ENABLED,
            actor=user,
            object_type="User",
            object_id=str(user.id),
            ip_address=get_client_ip(request),
        )

    otp_login(request, device)
    request.session["staff_last_activity"] = int(time.time())
    return backup_codes


def verify_totp_or_backup(*, request, user, token: str) -> bool:
    """Verify a TOTP code or static backup code and mark the session OTP-verified."""
    cleaned = token.strip().upper()
    if "-" in cleaned:
        static_device = StaticDevice.objects.filter(user=user, confirmed=True).first()
        if static_device is not None and static_device.verify_token(cleaned):
            otp_login(request, static_device)
            request.session["staff_last_activity"] = int(time.time())
            log_audit_event(
                action=AuditAction.TWO_FACTOR_VERIFIED,
                actor=user,
                object_type="User",
                object_id=str(user.id),
                ip_address=get_client_ip(request),
                metadata={"method": "backup_code"},
            )
            return True
    else:
        totp_device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
        if totp_device is not None and totp_device.verify_token(cleaned):
            otp_login(request, totp_device)
            request.session["staff_last_activity"] = int(time.time())
            log_audit_event(
                action=AuditAction.TWO_FACTOR_VERIFIED,
                actor=user,
                object_type="User",
                object_id=str(user.id),
                ip_address=get_client_ip(request),
                metadata={"method": "totp"},
            )
            return True

    log_audit_event(
        action=AuditAction.TWO_FACTOR_FAILED,
        actor=user,
        object_type="User",
        object_id=str(user.id),
        ip_address=get_client_ip(request),
        metadata={"stage": "verify"},
    )
    return False


def create_staff_user(
    *,
    email: str,
    full_name: str,
    phone: str,
    password: str,
    role_names: list[str],
    actor,
    ip_address: str | None = None,
):
    """Create a staff User with assigned role groups and audit entry."""
    normalized_email = email.strip().lower()
    valid_staff_roles = [r for r in role_names if r in STAFF_ROLES]
    if not valid_staff_roles:
        raise ValueError("At least one valid staff role is required.")

    with transaction.atomic():
        user = User.objects.create_user(
            email=normalized_email,
            password=password,
            full_name=full_name.strip(),
            phone=phone.strip(),
            is_staff=True,
        )
        groups = list(Group.objects.filter(name__in=valid_staff_roles))
        user.groups.set(groups)
        log_audit_event(
            action=AuditAction.ROLE_CHANGED,
            actor=actor,
            object_type="User",
            object_id=str(user.id),
            ip_address=ip_address,
            metadata={"op": "create_staff", "roles": sorted(g.name for g in groups)},
        )
    return user


def update_staff_user_roles_and_status(
    *,
    target_user,
    role_names: list[str],
    is_active: bool,
    actor,
    ip_address: str | None = None,
):
    """Update a staff user's roles and active flag (with self-lockout guard)."""
    valid_staff_roles = [r for r in role_names if r in STAFF_ROLES]
    if target_user.pk == actor.pk and not is_active:
        raise ValueError("You cannot deactivate your own account.")

    with transaction.atomic():
        locked = User.objects.select_for_update(of=("self",)).get(pk=target_user.pk)
        groups = list(Group.objects.filter(name__in=valid_staff_roles))
        locked.groups.set(groups)
        locked.is_staff = bool(groups)
        locked.is_active = is_active
        locked.save(update_fields=["is_staff", "is_active", "updated_at"])
        log_audit_event(
            action=AuditAction.ROLE_CHANGED,
            actor=actor,
            object_type="User",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={
                "op": "update_staff",
                "is_active": is_active,
                "roles": sorted(g.name for g in groups),
            },
        )
    return locked
