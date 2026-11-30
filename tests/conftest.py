"""Shared pytest fixtures for HMS tests."""

import pytest
from django.contrib.auth import get_user_model

User = get_user_model()


@pytest.fixture
def create_user(db):
    """Factory fixture for creating standard users."""

    def _create_user(email="patient@example.com", password="StrongTestPassword!123", **kwargs):
        kwargs.setdefault("full_name", "Test User")
        return User.objects.create_user(email=email, password=password, **kwargs)

    return _create_user
