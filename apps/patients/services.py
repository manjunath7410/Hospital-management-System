"""Write services for PatientProfile creation, contact updates, and MRN generation."""

from django.db import transaction

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event

from .models import PatientMRNCounter, PatientProfile


def generate_mrn() -> str:
    """
    Generate the next unique Medical Record Number (MRN-NNNNNN) under a row lock.

    Must be called inside transaction.atomic().
    """
    counter, _ = PatientMRNCounter.objects.select_for_update().get_or_create(
        id=1, defaults={"last_number": 0}
    )
    counter.last_number += 1
    counter.save(update_fields=["last_number"])
    return f"MRN-{counter.last_number:06d}"


def create_patient_profile(
    *,
    name: str,
    phone: str,
    email: str = "",
    date_of_birth=None,
    sex: str = "",
    address: str = "",
    emergency_contact: str = "",
    blood_group: str = "",
    allergies: str = "",
    user=None,
    actor=None,
    ip_address: str | None = None,
) -> PatientProfile:
    """Create a PatientProfile with an atomically generated MRN and audit entry."""
    normalized_email = email.strip().lower() if email else ""
    with transaction.atomic():
        mrn = generate_mrn()
        profile = PatientProfile.objects.create(
            user=user,
            mrn=mrn,
            name=name.strip(),
            phone=phone.strip(),
            email=normalized_email,
            date_of_birth=date_of_birth,
            sex=sex,
            address=address.strip(),
            emergency_contact=emergency_contact.strip(),
            blood_group=blood_group,
            allergies=allergies.strip(),
        )
        log_audit_event(
            action=AuditAction.PATIENT_PROFILE_CREATED,
            actor=actor or user,
            object_type="PatientProfile",
            object_id=str(profile.id),
            ip_address=ip_address,
            metadata={"has_user": user is not None},
        )
    return profile


def update_own_patient_contact(
    *,
    profile: PatientProfile,
    actor,
    phone: str,
    address: str = "",
    emergency_contact: str = "",
    ip_address: str | None = None,
) -> PatientProfile:
    """Allow a patient to update their own contact details."""
    with transaction.atomic():
        locked = PatientProfile.objects.select_for_update().get(pk=profile.pk)
        locked.phone = phone.strip()
        locked.address = address.strip()
        locked.emergency_contact = emergency_contact.strip()
        locked.save(update_fields=["phone", "address", "emergency_contact", "updated_at"])
        if locked.user_id:
            locked.user.phone = locked.phone
            locked.user.save(update_fields=["phone", "updated_at"])
        log_audit_event(
            action=AuditAction.PATIENT_PROFILE_UPDATED,
            actor=actor,
            object_type="PatientProfile",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={"scope": "own_contact"},
        )
    return locked


def update_patient_demographics(
    *,
    profile: PatientProfile,
    actor,
    name: str,
    phone: str,
    email: str = "",
    date_of_birth=None,
    sex: str = "",
    address: str = "",
    emergency_contact: str = "",
    blood_group: str = "",
    allergies: str = "",
    ip_address: str | None = None,
) -> PatientProfile:
    """Update patient demographics (used by reception / hospital admin)."""
    normalized_email = email.strip().lower() if email else ""
    with transaction.atomic():
        locked = PatientProfile.objects.select_for_update().get(pk=profile.pk)
        locked.name = name.strip()
        locked.phone = phone.strip()
        locked.email = normalized_email
        locked.date_of_birth = date_of_birth
        locked.sex = sex
        locked.address = address.strip()
        locked.emergency_contact = emergency_contact.strip()
        locked.blood_group = blood_group
        locked.allergies = allergies.strip()
        locked.save(
            update_fields=[
                "name",
                "phone",
                "email",
                "date_of_birth",
                "sex",
                "address",
                "emergency_contact",
                "blood_group",
                "allergies",
                "updated_at",
            ]
        )
        log_audit_event(
            action=AuditAction.PATIENT_PROFILE_UPDATED,
            actor=actor,
            object_type="PatientProfile",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={"scope": "staff_demographics"},
        )
    return locked
