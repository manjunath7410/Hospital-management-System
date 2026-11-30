"""Tests for role matrix enforcement, 2FA setup/verification, and staff idle timeout."""

import time
from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django_otp.oath import TOTP
from django_otp.plugins.otp_static.models import StaticDevice, StaticToken
from django_otp.plugins.otp_totp.models import TOTPDevice
from freezegun import freeze_time

from apps.accounts.roles import (
    ALL_ROLES,
    ROLE_DOCTOR,
    ROLE_HOSPITAL_ADMIN,
    ROLE_PATIENT,
    ROLE_RECEPTIONIST,
)
from apps.accounts.services import assign_user_roles
from apps.audit.models import AuditAction, AuditLog
from apps.patients.services import create_patient_profile

User = get_user_model()


def _make_user_with_role(email: str, role_name: str | None, verified_2fa: bool = False):
    user = User.objects.create_user(
        email=email,
        password="StrongPassword!123",
        full_name=f"User {email}",
        is_staff=role_name in (ROLE_RECEPTIONIST, ROLE_DOCTOR, ROLE_HOSPITAL_ADMIN),
    )
    if role_name:
        group, _ = Group.objects.get_or_create(name=role_name)
        user.groups.add(group)
    if role_name == ROLE_PATIENT:
        create_patient_profile(
            name=user.full_name,
            phone="9876543210",
            email=user.email,
            user=user,
        )
    if verified_2fa:
        TOTPDevice.objects.create(user=user, name="default", confirmed=True)
    return user


def _login_and_verify_2fa(user):
    client = Client()
    client.post(
        reverse("accounts:login"),
        data={"email": user.email, "password": "StrongPassword!123"},
    )
    device = TOTPDevice.objects.get(user=user, confirmed=True)
    totp = TOTP(device.bin_key, step=device.step, t0=device.t0, digits=device.digits)
    token = f"{totp.token():06d}"
    resp = client.post(reverse("accounts:2fa_verify"), data={"code": token})
    assert resp.status_code == 302
    return client


@pytest.mark.django_db
def test_groups_created_by_migration_and_command_idempotent():
    for role in ALL_ROLES:
        assert Group.objects.filter(name=role).exists()
    call_command("create_groups")
    assert Group.objects.filter(name__in=ALL_ROLES).count() == len(ALL_ROLES)


@pytest.mark.django_db
def test_role_matrix_across_all_phase2_protected_urls():
    patient = _make_user_with_role("p@example.com", ROLE_PATIENT)
    receptionist = _make_user_with_role("r@example.com", ROLE_RECEPTIONIST, verified_2fa=True)
    doctor = _make_user_with_role("d@example.com", ROLE_DOCTOR, verified_2fa=True)
    admin_user = _make_user_with_role("a@example.com", ROLE_HOSPITAL_ADMIN, verified_2fa=True)
    no_role_user = _make_user_with_role("norole@example.com", None)

    sample_patient_profile = patient.patient_profile
    staff_patient_url = reverse(
        "staffportal:patient_detail", kwargs={"patient_id": sample_patient_profile.id}
    )

    patient_urls = [
        reverse("portal:dashboard"),
        reverse("portal:profile"),
        reverse("portal:change_password"),
    ]
    staff_shared_urls = [
        reverse("staffportal:home"),
        reverse("staffportal:account"),
        reverse("staffportal:change_password"),
    ]

    # 1. Anonymous user -> redirected to login on all protected routes
    anon_client = Client()
    for url in patient_urls + staff_shared_urls + [staff_patient_url]:
        resp = anon_client.get(url)
        assert resp.status_code == 302
        assert reverse("accounts:login") in resp.url

    # 2. User with no role -> 403 on all protected routes (deny by default)
    norole_client = Client()
    norole_client.force_login(no_role_user)
    for url in patient_urls + staff_shared_urls + [staff_patient_url]:
        assert norole_client.get(url).status_code == 403

    # 3. Patient -> 200 on patient URLs, 403 on staff & 2FA URLs
    p_client = Client()
    p_client.force_login(patient)
    for url in patient_urls:
        assert p_client.get(url).status_code == 200
    for url in staff_shared_urls + [
        staff_patient_url,
        reverse("accounts:2fa_setup"),
        reverse("accounts:2fa_verify"),
    ]:
        assert p_client.get(url).status_code == 403

    # 4. Receptionist (2FA verified) -> 403 on patient URLs, 200 on staff & patient detail
    r_client = _login_and_verify_2fa(receptionist)
    for url in patient_urls:
        assert r_client.get(url).status_code == 403
    for url in staff_shared_urls + [staff_patient_url]:
        assert r_client.get(url).status_code == 200
    assert AuditLog.objects.filter(
        action=AuditAction.PATIENT_RECORD_VIEWED,
        actor=receptionist,
        object_id=str(sample_patient_profile.id),
    ).exists()

    # 5. Doctor (2FA verified) -> 403 on patient URLs & receptionist patient detail; 200 on shared
    d_client = _login_and_verify_2fa(doctor)
    for url in patient_urls + [staff_patient_url]:
        assert d_client.get(url).status_code == 403
    for url in staff_shared_urls:
        assert d_client.get(url).status_code == 200

    # 6. Hospital Admin (2FA verified) -> 403 on patient URLs, 200 on staff & patient detail
    a_client = _login_and_verify_2fa(admin_user)
    for url in patient_urls:
        assert a_client.get(url).status_code == 403
    for url in staff_shared_urls + [staff_patient_url]:
        assert a_client.get(url).status_code == 200


@pytest.mark.django_db
def test_staff_2fa_enrollment_backup_codes_and_enforcement():
    staff = _make_user_with_role("newstaff@example.com", ROLE_RECEPTIONIST, verified_2fa=False)
    client = Client()

    # Login redirects staff without TOTP device to 2fa_setup
    login_resp = client.post(
        reverse("accounts:login"),
        data={"email": staff.email, "password": "StrongPassword!123"},
    )
    assert login_resp.status_code == 302
    assert login_resp.url == reverse("accounts:2fa_setup")

    # Trying to access /staff/ directly also redirects to 2fa_setup
    staff_attempt = client.get(reverse("staffportal:home"))
    assert staff_attempt.status_code == 302
    assert staff_attempt.url == reverse("accounts:2fa_setup")

    setup_get = client.get(reverse("accounts:2fa_setup"))
    assert setup_get.status_code == 200
    assert b"data:image/svg+xml;base64," in setup_get.content

    # Wrong code fails and audits TWO_FACTOR_FAILED (and triggers 1s TOTP cooldown)
    base_time = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    with freeze_time(base_time) as frozen:
        bad_setup = client.post(reverse("accounts:2fa_setup"), data={"code": "000000"})
        assert bad_setup.status_code == 200
        assert b"Invalid verification code" in bad_setup.content
        assert AuditLog.objects.filter(action=AuditAction.TWO_FACTOR_FAILED, actor=staff).exists()

        # Advance past 1-second django-otp throttling cooldown and submit valid TOTP
        frozen.tick(delta=timedelta(seconds=2))
        pending = TOTPDevice.objects.get(user=staff, confirmed=False)
        totp = TOTP(pending.bin_key, step=pending.step, t0=pending.t0, digits=pending.digits)
        good_setup = client.post(
            reverse("accounts:2fa_setup"), data={"code": f"{totp.token():06d}"}
        )
        assert good_setup.status_code == 200
        assert b"Two-Factor Authentication Enabled" in good_setup.content
        assert StaticToken.objects.filter(device__user=staff).count() == 8
        assert AuditLog.objects.filter(action=AuditAction.TWO_FACTOR_ENABLED, actor=staff).exists()

        # Staff portal now accessible
        assert client.get(reverse("staffportal:home")).status_code == 200

        # New session requires 2FA verification; invalid code fails, backup code works once
        client2 = Client()
        login2 = client2.post(
            reverse("accounts:login"),
            data={"email": staff.email, "password": "StrongPassword!123"},
        )
        assert login2.status_code == 302
        assert login2.url == reverse("accounts:2fa_verify")
        assert client2.get(reverse("staffportal:home")).status_code == 302

        bad_verify = client2.post(reverse("accounts:2fa_verify"), data={"code": "999999"})
        assert bad_verify.status_code == 200
        assert b"Invalid verification or backup code" in bad_verify.content

        backup_token = StaticToken.objects.filter(device__user=staff).first().token
        verify_resp = client2.post(reverse("accounts:2fa_verify"), data={"code": backup_token})
        assert verify_resp.status_code == 302
        assert verify_resp.url == reverse("staffportal:home")
        assert client2.get(reverse("staffportal:home")).status_code == 200
        assert AuditLog.objects.filter(action=AuditAction.TWO_FACTOR_VERIFIED, actor=staff).exists()
        assert StaticDevice.objects.filter(user=staff).exists()


@pytest.mark.django_db
def test_patient_and_staff_password_change_views():
    patient = _make_user_with_role("pwpatient@example.com", ROLE_PATIENT)
    p_client = Client()
    p_client.force_login(patient)
    resp = p_client.post(
        reverse("portal:change_password"),
        data={
            "old_password": "StrongPassword!123",
            "new_password1": "NewPatientPass!456",
            "new_password2": "NewPatientPass!456",
        },
    )
    assert resp.status_code == 302
    patient.refresh_from_db()
    assert patient.check_password("NewPatientPass!456")

    staff = _make_user_with_role("pwstaff@example.com", ROLE_RECEPTIONIST, verified_2fa=True)
    s_client = _login_and_verify_2fa(staff)
    resp2 = s_client.post(
        reverse("staffportal:change_password"),
        data={
            "old_password": "StrongPassword!123",
            "new_password1": "NewStaffPass!456",
            "new_password2": "NewStaffPass!456",
        },
    )
    assert resp2.status_code == 302
    staff.refresh_from_db()
    assert staff.check_password("NewStaffPass!456")


@pytest.mark.django_db
def test_staff_idle_session_timeout_logs_out_and_audits():
    staff = _make_user_with_role("timeout@example.com", ROLE_DOCTOR, verified_2fa=True)
    client = _login_and_verify_2fa(staff)
    assert client.get(reverse("staffportal:home")).status_code == 200

    session = client.session
    session["staff_last_activity"] = int(time.time()) - (31 * 60)
    session.save()

    timed_out_resp = client.get(reverse("staffportal:home"))
    assert timed_out_resp.status_code == 302
    assert "timeout=1" in timed_out_resp.url
    assert AuditLog.objects.filter(action=AuditAction.SESSION_TIMED_OUT, actor=staff).exists()


@pytest.mark.django_db
def test_assign_user_roles_audits_change(create_user):
    admin_actor = _make_user_with_role("adminactor@example.com", ROLE_HOSPITAL_ADMIN, True)
    target = create_user(email="target@example.com")
    assert target.is_staff is False

    assign_user_roles(
        target_user=target,
        role_names=[ROLE_RECEPTIONIST],
        actor=admin_actor,
        ip_address="127.0.0.1",
    )
    target.refresh_from_db()
    assert target.is_staff is True
    assert target.groups.filter(name=ROLE_RECEPTIONIST).exists()
    assert AuditLog.objects.filter(
        action=AuditAction.ROLE_CHANGED,
        actor=admin_actor,
        object_id=str(target.id),
    ).exists()
