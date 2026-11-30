"""Tests for the custom User model and UserManager."""

import uuid

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError

User = get_user_model()


@pytest.mark.django_db
def test_create_user_normalizes_email_and_uses_uuid():
    user = User.objects.create_user(
        email="Alice.Smith@Example.COM",
        password="StrongPassword!123",
        full_name="Alice Smith",
        phone="+919876543210",
    )
    assert isinstance(user.id, uuid.UUID)
    assert user.email == "alice.smith@example.com"
    assert str(user) == "alice.smith@example.com"
    assert user.is_staff is False
    assert user.is_superuser is False
    assert user.is_email_verified is False
    assert user.check_password("StrongPassword!123")


@pytest.mark.django_db
def test_email_uniqueness_is_case_insensitive():
    User.objects.create_user(
        email="patient@example.com",
        password="StrongPassword!123",
        full_name="First User",
    )
    with pytest.raises(IntegrityError):
        User.objects.create_user(
            email="PATIENT@example.com",
            password="StrongPassword!123",
            full_name="Duplicate User",
        )


@pytest.mark.django_db
def test_mark_email_verified_sets_timestamp(create_user):
    user = create_user()
    assert user.is_email_verified is False
    user.mark_email_verified()
    user.refresh_from_db()
    assert user.is_email_verified is True
    assert user.email_verified_at is not None


@pytest.mark.django_db
def test_create_user_requires_email():
    with pytest.raises(ValueError, match="email"):
        User.objects.create_user(email="", password="StrongPassword!123", full_name="No Email")


@pytest.mark.django_db
def test_create_superuser_sets_flags_and_validates():
    su = User.objects.create_superuser(
        email="Admin@Example.COM",
        password="SuperStrongPassword!123",
        full_name="Super Admin",
    )
    assert su.is_staff is True
    assert su.is_superuser is True
    assert su.email == "admin@example.com"

    with pytest.raises(ValueError, match="is_staff=True"):
        User.objects.create_superuser(
            email="bad1@example.com",
            password="SuperStrongPassword!123",
            full_name="Bad1",
            is_staff=False,
        )

    with pytest.raises(ValueError, match="is_superuser=True"):
        User.objects.create_superuser(
            email="bad2@example.com",
            password="SuperStrongPassword!123",
            full_name="Bad2",
            is_superuser=False,
        )
