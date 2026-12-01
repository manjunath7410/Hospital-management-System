"""Tests for auth, registration, verification, password reset, lockout, and rate limits."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.roles import ROLE_PATIENT
from apps.audit.models import AuditAction, AuditLog
from apps.patients.models import PatientProfile

User = get_user_model()


@pytest.mark.django_db
def test_patient_registration_and_email_verification_flow():
    client = Client()
    mail.outbox.clear()

    resp = client.post(
        reverse("accounts:register"),
        data={
            "full_name": "Priya Nair",
            "email": "Priya.Nair@Example.COM",
            "phone": "+919876543210",
            "password1": "VeryStrongPass!987",
            "password2": "VeryStrongPass!987",
        },
    )
    assert resp.status_code == 302
    assert resp.url == reverse("accounts:register_pending")

    user = User.objects.get(email="priya.nair@example.com")
    assert user.groups.filter(name=ROLE_PATIENT).exists()
    assert not user.is_email_verified
    profile = PatientProfile.objects.get(user=user)
    assert profile.mrn.startswith("MRN-")

    assert AuditLog.objects.filter(action=AuditAction.USER_REGISTERED, actor=user).exists()
    assert AuditLog.objects.filter(action=AuditAction.PATIENT_PROFILE_CREATED, actor=user).exists()

    assert len(mail.outbox) == 1
    match = re.search(r"(/verify-email/[^\s]+)", mail.outbox[0].body)
    assert match is not None
    verify_path = match.group(1)

    verify_resp = client.get(verify_path)
    assert verify_resp.status_code == 200
    assert b"Email Verified" in verify_resp.content

    user.refresh_from_db()
    assert user.is_email_verified
    assert AuditLog.objects.filter(action=AuditAction.EMAIL_VERIFIED, actor=user).exists()

    # Token is single-use
    replay_resp = client.get(verify_path)
    assert replay_resp.status_code == 200
    assert b"Invalid or Expired" in replay_resp.content


@pytest.mark.django_db
def test_registration_does_not_enumerate_existing_email(create_user):
    create_user(email="existing@example.com")
    client = Client()
    mail.outbox.clear()

    resp = client.post(
        reverse("accounts:register"),
        data={
            "full_name": "Duplicate Attempt",
            "email": "EXISTING@example.com",
            "phone": "+919800000001",
            "password1": "VeryStrongPass!987",
            "password2": "VeryStrongPass!987",
        },
    )
    assert resp.status_code == 302
    assert resp.url == reverse("accounts:register_pending")
    assert User.objects.filter(email="existing@example.com").count() == 1
    assert len(mail.outbox) == 1
    assert "already registered" in mail.outbox[0].body


@pytest.mark.django_db
def test_login_case_insensitive_logout_and_no_cache_headers(create_user):
    from django.contrib.auth.models import Group

    from apps.patients.services import create_patient_profile

    user = create_user(email="patient1@example.com", password="VeryStrongPass!987")
    group, _ = Group.objects.get_or_create(name=ROLE_PATIENT)
    user.groups.add(group)
    create_patient_profile(name="Patient One", phone="9999999999", email=user.email, user=user)

    client = Client()
    bad_resp = client.post(
        reverse("accounts:login"),
        data={"email": "patient1@example.com", "password": "WrongPassword!123"},
    )
    assert bad_resp.status_code == 200
    assert b"Invalid email or password." in bad_resp.content
    assert AuditLog.objects.filter(action=AuditAction.LOGIN_FAILED).exists()

    good_resp = client.post(
        reverse("accounts:login"),
        data={"email": "PATIENT1@Example.com", "password": "VeryStrongPass!987"},
    )
    assert good_resp.status_code == 302
    assert good_resp.url == reverse("portal:dashboard")
    assert AuditLog.objects.filter(action=AuditAction.LOGIN_SUCCESS, actor=user).exists()

    dash = client.get(reverse("portal:dashboard"))
    assert dash.status_code == 200
    assert "no-store" in dash.headers.get("Cache-Control", "")
    assert dash.headers.get("Pragma") == "no-cache"

    # Logout must be POST only
    assert client.get(reverse("accounts:logout")).status_code == 405
    logout_resp = client.post(reverse("accounts:logout"))
    assert logout_resp.status_code == 302
    assert AuditLog.objects.filter(action=AuditAction.LOGOUT, actor=user).exists()


@pytest.mark.django_db
def test_password_reset_flow_does_not_reveal_email(create_user):
    user = create_user(email="resetme@example.com", password="OldStrongPass!123")
    client = Client()
    mail.outbox.clear()

    # Nonexistent email returns identical redirect
    unknown_resp = client.post(
        reverse("accounts:password_reset"),
        data={"email": "nobody@example.com"},
    )
    assert unknown_resp.status_code == 302
    assert unknown_resp.url == reverse("accounts:password_reset_done")
    assert len(mail.outbox) == 0

    known_resp = client.post(
        reverse("accounts:password_reset"),
        data={"email": "RESETME@example.com"},
    )
    assert known_resp.status_code == 302
    assert known_resp.url == reverse("accounts:password_reset_done")
    assert len(mail.outbox) == 1
    assert AuditLog.objects.filter(action=AuditAction.PASSWORD_RESET_REQUESTED, actor=user).exists()

    match = re.search(r"(/password-reset/[^\s]+)", mail.outbox[0].body)
    assert match is not None
    reset_url = match.group(1)

    form_page = client.get(reset_url, follow=True)
    assert form_page.status_code == 200
    post_url = form_page.request["PATH_INFO"]

    confirm_resp = client.post(
        post_url,
        data={
            "new_password1": "NewStrongPass!456",
            "new_password2": "NewStrongPass!456",
        },
        follow=True,
    )
    assert confirm_resp.status_code == 200
    assert b"Password Updated" in confirm_resp.content
    user.refresh_from_db()
    assert user.check_password("NewStrongPass!456")
    assert AuditLog.objects.filter(action=AuditAction.PASSWORD_RESET_COMPLETED, actor=user).exists()


@pytest.mark.django_db
def test_invalid_email_verification_uid_returns_error():
    client = Client()
    resp = client.get(
        reverse("accounts:verify_email", kwargs={"uidb64": "invalid", "token": "bad"})
    )
    assert resp.status_code == 200
    assert b"Invalid or Expired" in resp.content


@pytest.mark.django_db
@override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=3)
def test_account_lockout_and_audit_log(create_user):
    create_user(email="locktest@example.com", password="CorrectPassword!123")
    client = Client()

    for _ in range(3):
        resp = client.post(
            reverse("accounts:login"),
            data={"email": "locktest@example.com", "password": "WrongPassword!999"},
        )
    # 3rd failure hits AXES_FAILURE_LIMIT and returns lockout page (429)
    assert resp.status_code == 429
    assert b"Too Many Failed Sign-In Attempts" in resp.content
    assert AuditLog.objects.filter(action=AuditAction.LOGIN_LOCKED).exists()


@pytest.mark.django_db
@override_settings(RATELIMIT_ENABLED=True, RATELIMIT_REGISTER_LIMIT=2, RATELIMIT_REGISTER_WINDOW=60)
def test_registration_rate_limit():
    cache.clear()
    client = Client()
    payload = {
        "full_name": "Rate Test",
        "email": "rate@example.com",
        "phone": "9000000000",
        "password1": "VeryStrongPass!987",
        "password2": "VeryStrongPass!987",
    }
    assert client.post(reverse("accounts:register"), data=payload).status_code == 302
    assert client.post(reverse("accounts:register"), data=payload).status_code == 302
    blocked = client.post(reverse("accounts:register"), data=payload)
    assert blocked.status_code == 429
    cache.clear()


@pytest.mark.django_db
def test_resend_verification_email_for_unverified_and_verified(create_user):
    from django.contrib.auth.models import Group

    from apps.patients.services import create_patient_profile

    user = create_user(email="resend@example.com", password="VeryStrongPass!987")
    group, _ = Group.objects.get_or_create(name=ROLE_PATIENT)
    user.groups.add(group)
    create_patient_profile(name="Resend User", phone="9111111111", email=user.email, user=user)

    client = Client()
    client.force_login(user)
    mail.outbox.clear()

    resp = client.post(reverse("accounts:resend_verification"))
    assert resp.status_code == 302
    assert len(mail.outbox) == 1
    assert AuditLog.objects.filter(action=AuditAction.VERIFICATION_RESENT, actor=user).exists()

    user.mark_email_verified()
    mail.outbox.clear()
    resp2 = client.post(reverse("accounts:resend_verification"))
    assert resp2.status_code == 302
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_common_login_portal_selection_and_unified_home():
    client = Client()
    home_resp = client.get(reverse("portal:home"))
    assert home_resp.status_code == 200
    home_html = home_resp.content.decode()
    assert "Access Your Portal" in home_html
    assert "Patient Portal" in home_html
    assert "Administration Portal" in home_html
    assert "Shree Medicare" not in home_html

    for portal, register_hidden in (
        ("", False),
        ("invalid<xss>", False),
        ("patient", False),
        ("admin", True),
        ("staff", True),
    ):
        url = reverse("accounts:login") + (f"?portal={portal}" if portal else "")
        resp = client.get(url)
        assert resp.status_code == 200
        html = resp.content.decode()
        assert "js-portal-option" in html
        assert "js-toggle-password" in html
        assert "2FA Protected" not in html
        if register_hidden:
            assert 'id="js-patient-register-wrap" class="d-none"' in html
            assert reverse("accounts:first_time_admin") in html
        else:
            assert 'id="js-patient-register-wrap" class=""' in html


@pytest.mark.django_db
def test_first_time_admin_signin_page_and_cli_command(settings):
    from django.core.management import call_command
    from django.core.management.base import CommandError

    from apps.accounts.roles import ROLE_HOSPITAL_ADMIN

    client = Client()
    settings.DEBUG = False
    resp_prod = client.get(reverse("accounts:first_time_admin"))
    assert resp_prod.status_code == 200
    assert "First-Time Administration Sign In" in resp_prod.content.decode()
    assert "Local Development Mode Notice" not in resp_prod.content.decode()

    settings.DEBUG = True
    resp_dev = client.get(reverse("accounts:first_time_admin"))
    assert resp_dev.status_code == 200
    assert "Local Development Mode Notice" in resp_dev.content.decode()

    with pytest.raises(CommandError):
        call_command(
            "create_hospital_admin",
            email="badadmin@example.com",
            full_name="Bad Admin",
            password="short",
        )

    call_command(
        "create_hospital_admin",
        email="firstadmin@example.com",
        full_name="First Admin",
        phone="+919800001122",
        password="VeryStrongAdminPass!2026",
    )
    admin_user = User.objects.get(email="firstadmin@example.com")
    assert admin_user.is_staff is True
    assert admin_user.groups.filter(name=ROLE_HOSPITAL_ADMIN).exists()
    assert AuditLog.objects.filter(
        action=AuditAction.ROLE_CHANGED, object_id=str(admin_user.id)
    ).exists()
