"""Phase 8 tests: seed_demo guards/idempotency, readiness check, logging, proxy IP & prod checks."""

import io
import json
import logging

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, RequestFactory

from apps.appointments.models import Appointment
from apps.core.logging import JsonFormatter
from apps.core.utils import get_client_ip
from apps.directory.models import Department, DoctorProfile
from apps.patients.models import PatientProfile
from apps.records.models import VisitNote


@pytest.mark.django_db
def test_readiness_health_check_verifies_database():
    client = Client()
    resp = client.get("/health/ready/")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "ok"}


def test_json_formatter_outputs_valid_json():
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="hms.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="Health check %s",
        args=("ok",),
        exc_info=None,
    )
    rendered = formatter.format(record)
    parsed = json.loads(rendered)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "hms.test"
    assert parsed["message"] == "Health check ok"
    assert "timestamp" in parsed


def test_get_client_ip_respects_trusted_proxy_setting(settings):
    rf = RequestFactory()
    req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="203.0.113.9, 10.0.0.5")

    settings.USE_X_FORWARDED_FOR = False
    assert get_client_ip(req) == "10.0.0.5"

    settings.USE_X_FORWARDED_FOR = True
    assert get_client_ip(req) == "203.0.113.9"


@pytest.mark.django_db
def test_seed_demo_refuses_when_debug_false_or_prod_settings(settings, monkeypatch):
    settings.DEBUG = False
    with pytest.raises(CommandError, match="refuses to run"):
        call_command("seed_demo")

    settings.DEBUG = True
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "config.settings.prod")
    with pytest.raises(CommandError, match="refuses to run"):
        call_command("seed_demo")


@pytest.mark.django_db
def test_seed_demo_creates_fictional_data_and_is_idempotent(settings, monkeypatch):
    settings.DEBUG = True
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "config.settings.dev")
    monkeypatch.delenv("HMS_DEMO_PASSWORD", raising=False)

    out1 = io.StringIO()
    call_command("seed_demo", stdout=out1)
    text1 = out1.getvalue()
    assert "Generated one-time demo password" in text1
    assert "admin@demo.hms.local" in text1

    dept_count = Department.objects.count()
    doc_count = DoctorProfile.objects.count()
    pat_count = PatientProfile.objects.count()
    appt_count = Appointment.objects.count()
    note_count = VisitNote.objects.filter(finalised_at__isnull=False).count()

    assert dept_count >= 3
    assert doc_count >= 2
    assert pat_count >= 3
    assert appt_count >= 4
    assert note_count >= 1

    # Re-running seed_demo is idempotent and does not duplicate records
    out2 = io.StringIO()
    call_command("seed_demo", stdout=out2)
    assert Department.objects.count() == dept_count
    assert DoctorProfile.objects.count() == doc_count
    assert PatientProfile.objects.count() == pat_count
    assert Appointment.objects.count() == appt_count
    assert VisitNote.objects.filter(finalised_at__isnull=False).count() == note_count
