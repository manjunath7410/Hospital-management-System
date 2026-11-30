"""Write services for departments and doctor profiles."""

from decimal import Decimal

from django.contrib.auth.models import Group
from django.db import transaction

from apps.accounts.roles import ROLE_DOCTOR
from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event

from .models import Department, DoctorProfile


def create_department(
    *,
    name: str,
    description: str = "",
    is_active: bool = True,
    actor=None,
    ip_address: str | None = None,
) -> Department:
    with transaction.atomic():
        dept = Department.objects.create(
            name=name.strip(),
            description=description.strip(),
            is_active=is_active,
        )
        log_audit_event(
            action=AuditAction.DEPARTMENT_SAVED,
            actor=actor,
            object_type="Department",
            object_id=str(dept.id),
            ip_address=ip_address,
            metadata={"op": "create", "is_active": dept.is_active},
        )
    return dept


def update_department(
    *,
    department: Department,
    name: str,
    description: str = "",
    is_active: bool = True,
    actor=None,
    ip_address: str | None = None,
) -> Department:
    with transaction.atomic():
        locked = Department.objects.select_for_update().get(pk=department.pk)
        locked.name = name.strip()
        locked.description = description.strip()
        locked.is_active = is_active
        locked.save(update_fields=["name", "description", "is_active", "updated_at"])
        log_audit_event(
            action=AuditAction.DEPARTMENT_SAVED,
            actor=actor,
            object_type="Department",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={"op": "update", "is_active": locked.is_active},
        )
    return locked


def create_doctor_profile(
    *,
    user,
    department: Department,
    qualifications: str,
    registration_number: str,
    consultation_fee: Decimal,
    slot_length_minutes: int = 15,
    bio: str = "",
    accepts_online_booking: bool = True,
    is_active: bool = True,
    actor=None,
    ip_address: str | None = None,
) -> DoctorProfile:
    """Create a DoctorProfile and ensure the linked user has the doctors role."""
    with transaction.atomic():
        doctor_group, _ = Group.objects.get_or_create(name=ROLE_DOCTOR)
        user.groups.add(doctor_group)
        if not user.is_staff:
            user.is_staff = True
            user.save(update_fields=["is_staff", "updated_at"])

        doctor = DoctorProfile.objects.create(
            user=user,
            department=department,
            qualifications=qualifications.strip(),
            registration_number=registration_number.strip(),
            consultation_fee=consultation_fee,
            slot_length_minutes=slot_length_minutes,
            bio=bio.strip(),
            accepts_online_booking=accepts_online_booking,
            is_active=is_active,
        )
        log_audit_event(
            action=AuditAction.DOCTOR_SAVED,
            actor=actor,
            object_type="DoctorProfile",
            object_id=str(doctor.id),
            ip_address=ip_address,
            metadata={"op": "create", "is_active": doctor.is_active},
        )
    return doctor


def update_doctor_profile(
    *,
    doctor: DoctorProfile,
    department: Department,
    qualifications: str,
    registration_number: str,
    consultation_fee: Decimal,
    slot_length_minutes: int,
    bio: str = "",
    accepts_online_booking: bool = True,
    is_active: bool = True,
    actor=None,
    ip_address: str | None = None,
) -> DoctorProfile:
    with transaction.atomic():
        locked = DoctorProfile.objects.select_for_update().get(pk=doctor.pk)
        locked.department = department
        locked.qualifications = qualifications.strip()
        locked.registration_number = registration_number.strip()
        locked.consultation_fee = consultation_fee
        locked.slot_length_minutes = slot_length_minutes
        locked.bio = bio.strip()
        locked.accepts_online_booking = accepts_online_booking
        locked.is_active = is_active
        locked.save(
            update_fields=[
                "department",
                "qualifications",
                "registration_number",
                "consultation_fee",
                "slot_length_minutes",
                "bio",
                "accepts_online_booking",
                "is_active",
                "updated_at",
            ]
        )
        log_audit_event(
            action=AuditAction.DOCTOR_SAVED,
            actor=actor,
            object_type="DoctorProfile",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={"op": "update", "is_active": locked.is_active},
        )
    return locked
