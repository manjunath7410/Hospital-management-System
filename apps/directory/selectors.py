"""Read selectors for departments and doctors."""

from django.db.models import Count, Q, QuerySet
from django.http import Http404

from .models import Department, DoctorProfile


def list_active_departments() -> QuerySet[Department]:
    """Return active departments annotated with active doctor count."""
    return (
        Department.objects.filter(is_active=True)
        .annotate(
            active_doctor_count=Count(
                "doctors",
                filter=Q(doctors__is_active=True),
            )
        )
        .order_by("name")
    )


def list_all_departments() -> QuerySet[Department]:
    return Department.objects.annotate(doctor_count=Count("doctors")).order_by("name")


def get_department_for_admin(*, department_id) -> Department:
    try:
        return Department.objects.get(id=department_id)
    except Department.DoesNotExist as exc:
        raise Http404("Department not found.") from exc


def list_public_doctors(
    *,
    query: str = "",
    department_id: str | None = None,
    online_only: bool = False,
) -> QuerySet[DoctorProfile]:
    """Return active doctors in active departments with optional search and filters."""
    qs = (
        DoctorProfile.objects.select_related("user", "department")
        .filter(is_active=True, department__is_active=True, user__is_active=True)
        .order_by("user__full_name")
    )
    if query:
        q = query.strip()
        qs = qs.filter(
            Q(user__full_name__icontains=q)
            | Q(qualifications__icontains=q)
            | Q(department__name__icontains=q)
        )
    if department_id:
        qs = qs.filter(department_id=department_id)
    if online_only:
        qs = qs.filter(accepts_online_booking=True)
    return qs


def list_all_doctors() -> QuerySet[DoctorProfile]:
    return DoctorProfile.objects.select_related("user", "department").order_by("user__full_name")


def get_public_doctor_by_uuid(*, doctor_id) -> DoctorProfile:
    try:
        return DoctorProfile.objects.select_related("user", "department").get(
            id=doctor_id,
            is_active=True,
            department__is_active=True,
            user__is_active=True,
        )
    except DoctorProfile.DoesNotExist as exc:
        raise Http404("Doctor not found.") from exc


def get_doctor_for_admin(*, doctor_id) -> DoctorProfile:
    try:
        return DoctorProfile.objects.select_related("user", "department").get(id=doctor_id)
    except DoctorProfile.DoesNotExist as exc:
        raise Http404("Doctor not found.") from exc


def get_doctor_profile_for_user(*, user) -> DoctorProfile:
    try:
        return DoctorProfile.objects.select_related("user", "department").get(
            user=user, is_active=True
        )
    except DoctorProfile.DoesNotExist as exc:
        raise Http404("Doctor profile not found.") from exc
