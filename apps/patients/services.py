"""Write services for PatientProfile creation, contact updates, and MRN generation."""

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.accounts.roles import ROLE_PATIENT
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


def link_online_account_to_walkin_profile(
    *,
    walkin_profile: PatientProfile,
    online_user,
    actor,
    ip_address: str | None = None,
) -> PatientProfile:
    """
    Manually link a verified online patient User to an existing walk-in PatientProfile.

    Allowed ONLY when:
      - walkin_profile is active and currently has no linked user
      - online_user is a patient account (not staff)
      - online_user's own auto-created profile (if any) has zero appointments
    Moves online_user to walkin_profile and deactivates the empty profile.
    """
    from apps.appointments.models import Appointment

    if not online_user.groups.filter(name=ROLE_PATIENT).exists() or online_user.is_staff:
        raise ValidationError("Only patient online accounts can be linked to a patient record.")

    with transaction.atomic():
        locked_walkin = PatientProfile.objects.select_for_update(of=("self",)).get(
            pk=walkin_profile.pk
        )
        if not locked_walkin.is_active:
            raise ValidationError("Cannot link to an inactive patient record.")
        if locked_walkin.user_id is not None:
            raise ValidationError("This patient record is already linked to an online account.")

        old_profile = (
            PatientProfile.objects.select_for_update(of=("self",)).filter(user=online_user).first()
        )
        old_profile_id = ""
        if old_profile is not None:
            if Appointment.objects.filter(patient=old_profile).exists():
                raise ValidationError(
                    "Cannot link: the online account's profile already has appointments. "
                    "Merging two records with history is not supported."
                )
            old_profile_id = str(old_profile.id)
            old_profile.user = None
            old_profile.is_active = False
            old_profile.save(update_fields=["user", "is_active", "updated_at"])

        locked_walkin.user = online_user
        if not locked_walkin.email and online_user.email:
            locked_walkin.email = online_user.email
        locked_walkin.save(update_fields=["user", "email", "updated_at"])

        log_audit_event(
            action=AuditAction.ACCOUNT_LINKED,
            actor=actor,
            object_type="PatientProfile",
            object_id=str(locked_walkin.id),
            ip_address=ip_address,
            metadata={
                "user_id": str(online_user.id),
                "deactivated_profile_id": old_profile_id,
            },
        )
    return locked_walkin
