"""Tests for AuditLog immutability and PatientProfile scoping & concurrent MRN generation."""

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import connections
from django.http import Http404
from django.test import Client, RequestFactory, TransactionTestCase
from django.urls import reverse

from apps.accounts.roles import ROLE_PATIENT, ROLE_RECEPTIONIST
from apps.audit.admin import AuditLogAdmin
from apps.audit.models import AuditAction, AuditLog
from apps.audit.selectors import list_audit_logs
from apps.audit.services import log_audit_event
from apps.patients.models import PatientProfile
from apps.patients.selectors import get_patient_profile_for_staff, get_patient_profile_for_user
from apps.patients.services import (
    create_patient_profile,
    update_own_patient_contact,
    update_patient_demographics,
)

User = get_user_model()


@pytest.mark.django_db
def test_audit_log_is_strictly_append_only(create_user):
    user = create_user(email="auditor@example.com")
    entry = log_audit_event(
        action=AuditAction.LOGIN_SUCCESS,
        actor=user,
        object_type="User",
        object_id=str(user.id),
        ip_address="127.0.0.1",
    )

    entry.action = AuditAction.LOGOUT
    with pytest.raises(ValidationError, match="append-only"):
        entry.save()

    with pytest.raises(PermissionError, match="append-only"):
        entry.delete()

    with pytest.raises(PermissionError, match="append-only"):
        AuditLog.objects.all().update(action=AuditAction.LOGOUT)

    with pytest.raises(PermissionError, match="append-only"):
        AuditLog.objects.all().delete()

    assert list_audit_logs(action=AuditAction.LOGIN_SUCCESS).count() == 1


@pytest.mark.django_db
def test_patient_profile_scoping_and_contact_update(create_user):
    patient_group, _ = Group.objects.get_or_create(name=ROLE_PATIENT)

    user_a = create_user(email="patienta@example.com", full_name="Patient A")
    user_a.groups.add(patient_group)
    profile_a = create_patient_profile(
        name="Patient A", phone="1111111111", email=user_a.email, user=user_a
    )

    user_b = create_user(email="patientb@example.com", full_name="Patient B")
    user_b.groups.add(patient_group)
    profile_b = create_patient_profile(
        name="Patient B", phone="2222222222", email=user_b.email, user=user_b
    )

    client = Client()
    client.force_login(user_a)

    # Patient A only ever sees Patient A's MRN and data
    profile_page = client.get(reverse("portal:profile"))
    assert profile_page.status_code == 200
    assert profile_a.mrn.encode() in profile_page.content
    assert profile_b.mrn.encode() not in profile_page.content

    # Updating contact updates Patient A only
    resp = client.post(
        reverse("portal:profile"),
        data={
            "phone": "3333333333",
            "address": "12 MG Road",
            "emergency_contact": "Spouse: 4444444444",
        },
    )
    assert resp.status_code == 302
    profile_a.refresh_from_db()
    profile_b.refresh_from_db()
    user_a.refresh_from_db()
    assert profile_a.phone == "3333333333"
    assert user_a.phone == "3333333333"
    assert profile_b.phone == "2222222222"


@pytest.mark.django_db
def test_staff_can_update_patient_demographics(create_user):
    staff = create_user(email="rec@example.com", full_name="Receptionist")
    walkin = create_patient_profile(name="Walk In", phone="9000000001")
    updated = update_patient_demographics(
        profile=walkin,
        actor=staff,
        name="Walk In Updated",
        phone="9000000002",
        allergies="Penicillin",
        ip_address="127.0.0.1",
    )
    assert updated.name == "Walk In Updated"
    assert updated.allergies == "Penicillin"
    assert AuditLog.objects.filter(
        action=AuditAction.PATIENT_PROFILE_UPDATED,
        actor=staff,
        object_id=str(walkin.id),
    ).exists()


@pytest.mark.django_db
def test_update_own_patient_contact_service(create_user):
    user = create_user(email="contactsvc@example.com")
    profile = create_patient_profile(name="Contact User", phone="1234567890", user=user)
    updated = update_own_patient_contact(
        profile=profile,
        actor=user,
        phone="0987654321",
        address="New Address",
        emergency_contact="Parent",
    )
    assert updated.phone == "0987654321"
    assert updated.address == "New Address"


@pytest.mark.django_db
def test_patient_selectors_and_audit_admin_readonly(create_user):
    user = create_user(email="noprofile@example.com")
    with pytest.raises(Http404):
        get_patient_profile_for_user(user=user)

    rec = create_user(email="rec2@example.com")
    rec_group, _ = Group.objects.get_or_create(name=ROLE_RECEPTIONIST)
    rec.groups.add(rec_group)
    with pytest.raises(Http404):
        get_patient_profile_for_staff(patient_id=uuid.uuid4(), actor=rec)

    admin_obj = AuditLogAdmin(AuditLog, AdminSite())
    req = RequestFactory().get("/")
    req.user = user
    assert admin_obj.has_add_permission(req) is False
    assert admin_obj.has_change_permission(req) is False
    assert admin_obj.has_delete_permission(req) is False


class ConcurrentMRNGenerationTest(TransactionTestCase):
    """Verify safe unique sequential MRN generation across parallel PostgreSQL connections."""

    def test_parallel_patient_creation_generates_unique_mrns(self):
        def _worker(idx: int) -> str:
            connections.close_all()
            try:
                profile = create_patient_profile(
                    name=f"Concurrent Patient {idx}",
                    phone=f"90000000{idx:02d}",
                )
                return profile.mrn
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=6) as pool:
            mrns = list(pool.map(_worker, range(12)))

        assert len(mrns) == 12
        assert len(set(mrns)) == 12
        assert PatientProfile.objects.count() == 12
