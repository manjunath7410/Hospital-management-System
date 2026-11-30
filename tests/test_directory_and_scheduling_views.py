"""Tests for directory & scheduling services, public views, and staff portal role matrix."""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.http import Http404
from django.test import Client
from django.urls import reverse
from django_otp.oath import TOTP
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.accounts.roles import (
    ROLE_DOCTOR,
    ROLE_HOSPITAL_ADMIN,
    ROLE_PATIENT,
    ROLE_RECEPTIONIST,
)
from apps.directory.selectors import (
    get_department_for_admin,
    get_doctor_for_admin,
    get_doctor_profile_for_user,
)
from apps.directory.services import (
    create_department,
    create_doctor_profile,
    update_department,
    update_doctor_profile,
)
from apps.patients.services import create_patient_profile
from apps.scheduling.models import ApprovalStatus, ExceptionType, Holiday, ScheduleException
from apps.scheduling.selectors import (
    get_exception_by_uuid,
    get_holiday_by_uuid,
    get_weekly_schedule_for_doctor,
    list_pending_exceptions,
)
from apps.scheduling.services import (
    add_weekly_schedule,
    create_holiday,
    create_schedule_exception,
    review_schedule_exception,
)

User = get_user_model()
IST = ZoneInfo("Asia/Kolkata")


def _make_verified_staff(email: str, role: str):
    user = User.objects.create_user(
        email=email,
        password="StrongPassword!123",
        full_name=f"Staff {email}",
        is_staff=True,
    )
    group, _ = Group.objects.get_or_create(name=role)
    user.groups.add(group)
    TOTPDevice.objects.create(user=user, name="default", confirmed=True)
    return user


def _login_staff(user):
    client = Client()
    client.post(
        reverse("accounts:login"),
        data={"email": user.email, "password": "StrongPassword!123"},
    )
    dev = TOTPDevice.objects.get(user=user, confirmed=True)
    totp = TOTP(dev.bin_key, step=dev.step, t0=dev.t0, digits=dev.digits)
    client.post(reverse("accounts:2fa_verify"), data={"code": f"{totp.token():06d}"})
    return client


@pytest.mark.django_db
def test_weekly_schedule_prevents_overlap_but_allows_touching_boundaries():
    user = User.objects.create_user(
        email="scheddoc@example.com", password="StrongPassword!123", full_name="Kiran Mehta"
    )
    dept = create_department(name="Cardiology")
    doc = create_doctor_profile(
        user=user,
        department=dept,
        qualifications="MD, DM",
        registration_number="MCI-1001",
        consultation_fee=Decimal("800.00"),
    )

    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
    # Touching boundary [12:00, 15:00) is valid
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(12, 0), end_time=time(15, 0))

    # Overlapping [11:30, 13:00) is rejected
    with pytest.raises(ValidationError, match="overlaps"):
        add_weekly_schedule(doctor=doc, weekday=0, start_time=time(11, 30), end_time=time(13, 0))

    # Reversed times rejected
    with pytest.raises(ValidationError, match="after start"):
        add_weekly_schedule(doctor=doc, weekday=1, start_time=time(14, 0), end_time=time(13, 0))


@pytest.mark.django_db
def test_public_directory_search_filter_and_no_n_plus_one(django_assert_num_queries):
    cardio = create_department(name="Cardiology", description="Heart care")
    neuro = create_department(name="Neurology", description="Brain & nerves")
    inactive_dept = create_department(name="Archived Dept", is_active=False)

    for idx in range(5):
        u = User.objects.create_user(
            email=f"doc{idx}@example.com",
            password="StrongPassword!123",
            full_name=f"Doctor {idx}",
        )
        create_doctor_profile(
            user=u,
            department=cardio if idx < 3 else neuro,
            qualifications="MBBS, MD",
            registration_number=f"REG-{idx}",
            consultation_fee=Decimal("600.00"),
            accepts_online_booking=(idx % 2 == 0),
        )

    inactive_user = User.objects.create_user(
        email="inact@example.com", password="StrongPassword!123", full_name="Hidden Doc"
    )
    inactive_doc = create_doctor_profile(
        user=inactive_user,
        department=inactive_dept,
        qualifications="MBBS",
        registration_number="REG-HIDDEN",
        consultation_fee=Decimal("500.00"),
    )

    client = Client()
    assert client.get(reverse("portal:home")).status_code == 200
    assert client.get(reverse("portal:department_list")).status_code == 200

    # Doctor list query count should stay constant regardless of result count
    with django_assert_num_queries(3):
        list_resp = client.get(reverse("portal:doctor_list"))
    assert list_resp.status_code == 200
    assert b"Doctor 0" in list_resp.content
    assert b"Hidden Doc" not in list_resp.content

    # Search and filter
    filtered = client.get(
        reverse("portal:doctor_list"),
        data={"q": "Doctor 1", "department": str(cardio.id)},
    )
    assert filtered.status_code == 200
    assert b"Doctor 1" in filtered.content
    assert b"Doctor 4" not in filtered.content

    online_resp = client.get(reverse("portal:doctor_list"), data={"online_only": "1"})
    assert b"Doctor 0" in online_resp.content
    assert b"Doctor 1" not in online_resp.content

    # Detail view: active works, inactive returns 404
    active_doc = cardio.doctors.first()
    assert (
        client.get(reverse("portal:doctor_detail", kwargs={"doctor_id": active_doc.id})).status_code
        == 200
    )
    assert (
        client.get(
            reverse("portal:doctor_detail", kwargs={"doctor_id": inactive_doc.id})
        ).status_code
        == 404
    )


@pytest.mark.django_db
def test_phase3_role_matrix_and_admin_doctor_workflows():
    patient_user = User.objects.create_user(
        email="pat3@example.com", password="StrongPassword!123", full_name="Pat Three"
    )
    p_group, _ = Group.objects.get_or_create(name=ROLE_PATIENT)
    patient_user.groups.add(p_group)
    create_patient_profile(name="Pat Three", phone="9999999999", user=patient_user)

    receptionist = _make_verified_staff("rec3@example.com", ROLE_RECEPTIONIST)
    admin_user = _make_verified_staff("adm3@example.com", ROLE_HOSPITAL_ADMIN)

    # Create a candidate user who will become a doctor
    doc_user = _make_verified_staff("doc3@example.com", ROLE_DOCTOR)
    dept = create_department(name="Orthopedics")
    doctor = create_doctor_profile(
        user=doc_user,
        department=dept,
        qualifications="MS Ortho",
        registration_number="ORT-300",
        consultation_fee=Decimal("700.00"),
    )

    # Admin-only URLs
    admin_urls = [
        reverse("staffportal:admin_departments"),
        reverse("staffportal:admin_department_edit", kwargs={"department_id": dept.id}),
        reverse("staffportal:admin_doctors"),
        reverse("staffportal:admin_doctor_edit", kwargs={"doctor_id": doctor.id}),
        reverse("staffportal:admin_doctor_schedule", kwargs={"doctor_id": doctor.id}),
        reverse("staffportal:admin_leave_list"),
        reverse("staffportal:admin_holidays"),
    ]
    doctor_urls = [
        reverse("staffportal:doctor_schedule"),
        reverse("staffportal:doctor_leave"),
    ]

    # Patient gets 403 on all staff URLs
    p_client = Client()
    p_client.force_login(patient_user)
    for url in admin_urls + doctor_urls:
        assert p_client.get(url).status_code == 403

    # Receptionist gets 403 on doctor and admin URLs
    r_client = _login_staff(receptionist)
    for url in admin_urls + doctor_urls:
        assert r_client.get(url).status_code == 403

    # Doctor gets 200 on doctor URLs, 403 on admin URLs
    d_client = _login_staff(doc_user)
    for url in doctor_urls:
        assert d_client.get(url).status_code == 200
    for url in admin_urls:
        assert d_client.get(url).status_code == 403

    # Doctor submits leave request via view
    leave_resp = d_client.post(
        reverse("staffportal:doctor_leave"),
        data={
            "start_dt": "2026-12-10T09:00",
            "end_dt": "2026-12-10T17:00",
            "reason": "Medical conference",
        },
    )
    assert leave_resp.status_code == 302
    exc = ScheduleException.objects.get(doctor=doctor, type=ExceptionType.LEAVE)
    assert exc.approval_status == ApprovalStatus.PENDING

    # Hospital Admin accesses all admin URLs, approves leave, manages holiday & schedule
    a_client = _login_staff(admin_user)
    for url in admin_urls:
        assert a_client.get(url).status_code == 200
    for url in doctor_urls:
        assert a_client.get(url).status_code == 403

    approve_resp = a_client.post(
        reverse("staffportal:admin_leave_approve", kwargs={"exception_id": exc.id})
    )
    assert approve_resp.status_code == 302
    exc.refresh_from_db()
    assert exc.approval_status == ApprovalStatus.APPROVED

    # Duplicate review rejected gracefully
    with pytest.raises(ValidationError, match="Only pending"):
        review_schedule_exception(exception=exc, approve=False, actor=admin_user)

    # Admin creates & deletes a holiday
    a_client.post(
        reverse("staffportal:admin_holidays"),
        data={"date": "2026-12-25", "name": "Christmas"},
    )
    holiday = Holiday.objects.get(date=date(2026, 12, 25))
    a_client.post(reverse("staffportal:admin_holiday_delete", kwargs={"holiday_id": holiday.id}))
    assert not Holiday.objects.filter(id=holiday.id).exists()

    # Admin adds and removes weekly session
    a_client.post(
        reverse("staffportal:admin_doctor_schedule", kwargs={"doctor_id": doctor.id}),
        data={
            "add_weekly": "1",
            "weekday": "0",
            "start_time": "09:00",
            "end_time": "12:00",
        },
    )
    session = doctor.weekly_schedules.first()
    assert session is not None
    a_client.post(
        reverse(
            "staffportal:admin_schedule_remove",
            kwargs={"doctor_id": doctor.id, "schedule_id": session.id},
        )
    )
    assert not doctor.weekly_schedules.exists()


@pytest.mark.django_db
def test_department_and_doctor_update_services_and_duplicate_holiday(create_user):
    dept = create_department(name="ENT")
    updated_dept = update_department(
        department=dept, name="ENT & Head", description="Updated", is_active=True
    )
    assert updated_dept.name == "ENT & Head"

    user = create_user(email="entdoc@example.com")
    doc = create_doctor_profile(
        user=user,
        department=dept,
        qualifications="MS ENT",
        registration_number="ENT-1",
        consultation_fee=Decimal("400.00"),
    )
    updated_doc = update_doctor_profile(
        doctor=doc,
        department=dept,
        qualifications="MS ENT, DNB",
        registration_number="ENT-1",
        consultation_fee=Decimal("550.00"),
        slot_length_minutes=20,
        accepts_online_booking=False,
    )
    assert updated_doc.slot_length_minutes == 20
    assert updated_doc.accepts_online_booking is False

    create_holiday(holiday_date=date(2026, 12, 31), name="Year End")
    with pytest.raises(ValidationError, match="already configured"):
        create_holiday(holiday_date=date(2026, 12, 31), name="Dup")

    with pytest.raises(ValidationError, match="End date/time"):
        create_schedule_exception(
            doctor=doc,
            start_dt=datetime(2026, 12, 10, 12, 0, tzinfo=IST),
            end_dt=datetime(2026, 12, 10, 11, 0, tzinfo=IST),
            exception_type=ExceptionType.LEAVE,
            reason="Invalid",
        )


@pytest.mark.django_db
def test_phase3_selectors_404_and_pending_list(create_user):
    dept = create_department(name="Pediatrics")
    doc_user = create_user(email="ped@example.com")
    doc = create_doctor_profile(
        user=doc_user,
        department=dept,
        qualifications="MD Ped",
        registration_number="PED-1",
        consultation_fee=Decimal("450.00"),
    )
    create_schedule_exception(
        doctor=doc,
        start_dt=datetime(2026, 12, 15, 9, 0, tzinfo=IST),
        end_dt=datetime(2026, 12, 15, 12, 0, tzinfo=IST),
        exception_type=ExceptionType.LEAVE,
        reason="Leave",
    )
    assert list_pending_exceptions().count() == 1
    assert get_doctor_profile_for_user(user=doc_user) == doc

    missing = uuid.uuid4()
    with pytest.raises(Http404):
        get_department_for_admin(department_id=missing)
    with pytest.raises(Http404):
        get_doctor_for_admin(doctor_id=missing)
    with pytest.raises(Http404):
        get_doctor_profile_for_user(user=create_user(email="notdoc@example.com"))
    with pytest.raises(Http404):
        get_weekly_schedule_for_doctor(schedule_id=missing, doctor=doc)
    with pytest.raises(Http404):
        get_exception_by_uuid(exception_id=missing)
    with pytest.raises(Http404):
        get_holiday_by_uuid(holiday_id=missing)
