"""Phase 1 smoke tests: health check, PostgreSQL engine, settings, and error pages."""

import pytest
from django.conf import settings
from django.db import connection
from django.test import Client, RequestFactory

from apps.core.views import handler403, handler404, handler500


@pytest.mark.django_db
def test_health_check_returns_ok():
    client = Client()
    response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_database_is_postgresql_16_or_newer():
    assert connection.vendor == "postgresql"
    assert connection.pg_version >= 160000


def test_atomic_requests_is_disabled():
    assert settings.ATOMIC_REQUESTS is False
    assert settings.DATABASES["default"]["ATOMIC_REQUESTS"] is False


def test_timezone_and_hospital_timezone_configured():
    assert settings.USE_TZ is True
    assert settings.TIME_ZONE == "UTC"
    assert settings.HOSPITAL_TIMEZONE == "Asia/Kolkata"


def test_argon2_is_primary_hasher_in_base_settings():
    from config.settings import base

    assert base.PASSWORD_HASHERS[0] == "django.contrib.auth.hashers.Argon2PasswordHasher"


def test_error_handlers_render_cleanly():
    rf = RequestFactory()
    req = rf.get("/nonexistent/")

    resp_403 = handler403(req)
    assert resp_403.status_code == 403
    assert b"Access Denied" in resp_403.content

    resp_404 = handler404(req)
    assert resp_404.status_code == 404
    assert b"Page Not Found" in resp_404.content

    resp_500 = handler500(req)
    assert resp_500.status_code == 500
    assert b"Something Went Wrong" in resp_500.content
