"""Read selectors for PatientProfile with strict queryset scoping."""

from django.contrib.auth import get_user_model
from django.db.models import Count, Q, QuerySet
from django.http import Http404

from apps.accounts.roles import ROLE_HOSPITAL_ADMIN, ROLE_PATIENT, ROLE_RECEPTIONIST, user_has_role

from .models import PatientProfile

User = get_user_model()


def get_patient_profile_for_user(*, user) -> PatientProfile:
    """Return the active PatientProfile belonging to user, or raise Http404."""
    try:
        return PatientProfile.objects.select_related("user").get(user=user, is_active=True)
    except PatientProfile.DoesNotExist as exc:
        raise Http404("Patient profile not found.") from exc


def get_patient_profile_for_staff(*, patient_id, actor) -> PatientProfile:
    """
    Fetch a PatientProfile by UUID for authorized staff (Receptionist or Hospital Admin).

    Any unauthorized or missing lookup returns Http404.
    """
    if not user_has_role(actor, ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN):
        raise Http404("Patient profile not found.")
    try:
        return PatientProfile.objects.select_related("user").get(id=patient_id, is_active=True)
    except PatientProfile.DoesNotExist as exc:
        raise Http404("Patient profile not found.") from exc


def search_patients_for_staff(*, query: str = "", actor) -> QuerySet[PatientProfile]:
    """Search active patients by MRN, name, phone, or email (Receptionist & Admin only)."""
    if not user_has_role(actor, ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN):
        return PatientProfile.objects.none()
    qs = PatientProfile.objects.select_related("user").filter(is_active=True)
    if query:
        q = query.strip()
        qs = qs.filter(
            Q(mrn__icontains=q)
            | Q(name__icontains=q)
            | Q(phone__icontains=q)
            | Q(email__icontains=q)
        )
    return qs.order_by("name", "mrn")


def list_linkable_online_users():
    """Return online patient accounts whose profile has zero appointments."""
    return (
        User.objects.filter(
            is_active=True,
            is_staff=False,
            groups__name=ROLE_PATIENT,
        )
        .annotate(appt_count=Count("patient_profile__appointments"))
        .filter(appt_count=0)
        .order_by("email")
        .distinct()
    )
