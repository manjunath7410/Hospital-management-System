"""Read selectors for PatientProfile with strict queryset scoping."""

from django.http import Http404

from apps.accounts.roles import ROLE_HOSPITAL_ADMIN, ROLE_RECEPTIONIST, user_has_role

from .models import PatientProfile


def get_patient_profile_for_user(*, user) -> PatientProfile:
    """Return the active PatientProfile belonging to user, or raise Http404."""
    try:
        return PatientProfile.objects.select_related("user").get(user=user, is_active=True)
    except PatientProfile.DoesNotExist as exc:
        raise Http404("Patient profile not found.") from exc


def get_patient_profile_for_staff(*, patient_id, actor) -> PatientProfile:
    """
    Fetch a PatientProfile by UUID for authorized staff (Receptionist or Hospital Admin).

    Doctors can only view demographics of patients with appointments with them (Phase 4/6).
    Any unauthorized or missing lookup returns Http404 / PermissionDenied at the view boundary.
    """
    if not user_has_role(actor, ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN):
        raise Http404("Patient profile not found.")
    try:
        return PatientProfile.objects.select_related("user").get(id=patient_id, is_active=True)
    except PatientProfile.DoesNotExist as exc:
        raise Http404("Patient profile not found.") from exc
