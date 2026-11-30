"""Read selectors for staff user management."""

from django.contrib.auth import get_user_model
from django.db.models import QuerySet
from django.http import Http404

from .roles import STAFF_ROLES

User = get_user_model()


def list_staff_users() -> QuerySet:
    return (
        User.objects.filter(groups__name__in=STAFF_ROLES)
        .prefetch_related("groups")
        .order_by("full_name", "email")
        .distinct()
    )


def get_staff_user_by_uuid(*, user_id):
    try:
        return User.objects.prefetch_related("groups").get(id=user_id)
    except User.DoesNotExist as exc:
        raise Http404("Staff account not found.") from exc
