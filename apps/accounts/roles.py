"""Role definitions and group helpers (Django Groups, deny by default)."""

from django.contrib.auth.models import Group

ROLE_PATIENT = "patients"
ROLE_RECEPTIONIST = "receptionists"
ROLE_DOCTOR = "doctors"
ROLE_HOSPITAL_ADMIN = "hospital_admins"

ALL_ROLES = (
    ROLE_PATIENT,
    ROLE_RECEPTIONIST,
    ROLE_DOCTOR,
    ROLE_HOSPITAL_ADMIN,
)

STAFF_ROLES = (
    ROLE_RECEPTIONIST,
    ROLE_DOCTOR,
    ROLE_HOSPITAL_ADMIN,
)


def ensure_groups_exist() -> None:
    """Idempotently create all HMS role groups."""
    for group_name in ALL_ROLES:
        Group.objects.get_or_create(name=group_name)


def normalize_axes_username(request, credentials) -> str:
    """Normalize login email/username to lowercase for django-axes tracking."""
    raw = credentials.get("username") or credentials.get("email") or ""
    return raw.strip().lower()


def user_has_role(user, *roles: str) -> bool:
    """Return True if user is authenticated, active, and belongs to at least one given role."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    return user.groups.filter(name__in=roles).exists()


def is_staff_user(user) -> bool:
    """Return True if user is an active member of any staff role."""
    return user_has_role(user, *STAFF_ROLES)
