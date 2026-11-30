"""Phase 7 tests: send_notifications idempotency/retries, reports, CSV export & audit viewer."""

import csv
import io
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django_otp.oath import TOTP
from django_otp.plugins.otp_totp.models import TOTPDevice
from freezegun import freeze_time

from apps.accounts.roles import (
    ROLE_DOCTOR,
    ROLE_HOSPITAL_ADMIN,
    ROLE_PATIENT,
    ROLE_RECEPTIONIST,
)
from apps.appointments.models import AppointmentStatus, BookingSource
from apps.appointments.services import (
    book_appointment,
    cancel_appointment,
    checkin_appointment,
    complete_consultation,
    mark_noshow_appointment,
    start_consultation,
)
from apps.audit.models import AuditAction, AuditLog
from apps.core.utils import sanitize_csv_cell
from apps.directory.services import create_department, create_doctor_profile
from apps.notifications.models import NotificationOutbox, NotificationStatus, NotificationType
from apps.notifications.senders import BaseNotificationSender
from apps.notifications.services import process_pending_notifications
from apps.patients.services import create_patient_profile
from apps.records.services import add_prescription_item, finalise_visit_note, save_visit_note_draft
from apps.scheduling.models import Weekday
from apps.scheduling.services import add_weekly_schedule

User = get_user_model()
IST = ZoneInfo("Asia/Kolkata")


class _FailingSender(BaseNotificationSender):
    def send(self, *, outbox, subject: str, body: str) -> None:
        raise RuntimeError("SMTP 421 temporary failure")


def _make_verified_staff(email: str, role: str, full_name: str = ""):
    user = User.objects.create_user(
        email=email,
        password="StrongPassword!123",
        full_name=full_name or f"Staff {email}",
        is_staff=True,
    )
    group, _ = Group.objects.get_or_create(name=role)
    user.groups.add(group)
    TOTPDevice.objects.create(user=user, name="default", confirmed=True)
    return user


def _login_staff(user) -> Client:
    client = Client()
    client.post(
        reverse("accounts:login"),
        data={"email": user.email, "password": "StrongPassword!123"},
    )
    dev = TOTPDevice.objects.get(user=user, confirmed=True)
    totp = TOTP(dev.bin_key, step=dev.step, t0=dev.t0, digits=dev.digits)
    client.post(reverse("accounts:2fa_verify"), data={"code": f"{totp.token():06d}"})
    return client


def _make_patient(email: str, full_name: str = "Patient P7"):
    user = None
    if email:
        user = User.objects.create_user(
            email=email,
            password="StrongPassword!123",
            full_name=full_name,
            email_verified_at=datetime(2026, 12, 1, 8, 0, tzinfo=IST),
        )
        group, _ = Group.objects.get_or_create(name=ROLE_PATIENT)
        user.groups.add(group)
    return create_patient_profile(
        name=full_name,
        phone="+919800001234",
        email=email,
        user=user,
    )


def _setup_doctor(email: str, name: str, dept_name: str, reg: str):
    dept = create_department(name=dept_name)
    doc_user = _make_verified_staff(email, ROLE_DOCTOR, full_name=name)
    doctor = create_doctor_profile(
        user=doc_user,
        department=dept,
        qualifications="MBBS, MD",
        registration_number=reg,
        consultation_fee=Decimal("500.00"),
        slot_length_minutes=15,
    )
    add_weekly_schedule(
        doctor=doctor,
        weekday=Weekday.MONDAY,
        start_time=time(9, 0),
        end_time=time(13, 0),
    )
    return doc_user, doctor, dept


@pytest.mark.django_db
@freeze_time("2026-12-07T03:00:00Z")  # Monday 08:30 IST
def test_send_notifications_idempotent_excludes_clinical_content_and_retries_with_backoff():
    doc_user, doctor, _ = _setup_doctor(
        "dr.p7@hms.local", "Dr. Kavita Rao", "Cardiology", "REG-P7-01"
    )
    patient = _make_patient("pat.p7@example.com", "Asha Sharma")
    walkin_no_email = _make_patient("", "No Email Walkin")

    # Booking >24h away creates BOTH BOOKING_CONFIRMATION (due now) & REMINDER_24H (future)
    appt = book_appointment(
        patient=patient,
        doctor=doctor,
        start_at=datetime(2026, 12, 14, 10, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        reason="Severe chest tightness since yesterday",
        booked_by=patient.user,
    )
    # Walk-in without email creates zero outbox rows
    book_appointment(
        patient=walkin_no_email,
        doctor=doctor,
        start_at=datetime(2026, 12, 7, 9, 0, tzinfo=IST),
        source=BookingSource.WALK_IN,
        reason="Knee pain",
    )
    assert NotificationOutbox.objects.filter(appointment__patient=walkin_no_email).count() == 0

    # Attach clinical visit note; verify notification email excludes ALL clinical text
    note = save_visit_note_draft(
        appointment=appt,
        doctor_user=doc_user,
        symptoms="Substernal pain",
        diagnosis="Unstable angina",
        clinical_notes="Urgent ECG advised",
        advice="Avoid exertion",
    )
    add_prescription_item(
        visit_note=note,
        doctor_user=doc_user,
        medicine="Aspirin 75mg",
        dose="1 tablet",
        frequency="OD",
        duration="30 days",
    )

    # First run delivers confirmation only (24h reminder is scheduled for 2026-12-13)
    mail.outbox.clear()
    out = io.StringIO()
    call_command("send_notifications", stdout=out)
    assert len(mail.outbox) == 1
    sent_msg = mail.outbox[0]
    assert appt.ref_code in sent_msg.subject
    assert "Dr. Dr. Kavita Rao" in sent_msg.body or "Kavita Rao" in sent_msg.body
    for sensitive in (
        "Severe chest tightness",
        "Substernal pain",
        "Unstable angina",
        "Urgent ECG",
        "Aspirin 75mg",
        "Avoid exertion",
    ):
        assert sensitive not in sent_msg.subject
        assert sensitive not in sent_msg.body

    # Running command a second time sends NO duplicates
    call_command("send_notifications", stdout=out)
    assert len(mail.outbox) == 1

    # Reminder row stays PENDING until scheduled time, then sends once when due
    reminder = NotificationOutbox.objects.get(appointment=appt, type=NotificationType.REMINDER_24H)
    assert reminder.status == NotificationStatus.PENDING
    res_future = process_pending_notifications(
        now=datetime(2026, 12, 13, 10, 5, tzinfo=IST),
    )
    assert res_future["sent"] == 1
    assert len(mail.outbox) == 2

    # Retry with exponential backoff up to max_attempts -> transitions to FAILED
    appt2 = book_appointment(
        patient=patient,
        doctor=doctor,
        start_at=datetime(2026, 12, 21, 11, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=patient.user,
    )
    conf2 = NotificationOutbox.objects.get(
        appointment=appt2, type=NotificationType.BOOKING_CONFIRMATION
    )
    t0 = datetime(2026, 12, 7, 8, 35, tzinfo=IST)
    r1 = process_pending_notifications(
        now=t0, sender=_FailingSender(), max_attempts=3, base_backoff_seconds=60
    )
    assert r1["retried"] == 1
    conf2.refresh_from_db()
    assert conf2.status == NotificationStatus.PENDING
    assert conf2.attempts == 1
    assert conf2.scheduled_at == t0 + timedelta(seconds=60)
    assert "SMTP 421" in conf2.last_error

    # Before backoff elapsed -> nothing processed
    r_early = process_pending_notifications(
        now=t0 + timedelta(seconds=30),
        sender=_FailingSender(),
        max_attempts=3,
        base_backoff_seconds=60,
    )
    assert r_early["processed"] == 0

    # 2nd failure -> 120s backoff
    r2 = process_pending_notifications(
        now=t0 + timedelta(seconds=60),
        sender=_FailingSender(),
        max_attempts=3,
        base_backoff_seconds=60,
    )
    assert r2["retried"] == 1
    conf2.refresh_from_db()
    assert conf2.attempts == 2
    assert conf2.scheduled_at == t0 + timedelta(seconds=60 + 120)

    # 3rd failure hits max_attempts=3 -> FAILED
    r3 = process_pending_notifications(
        now=t0 + timedelta(seconds=180),
        sender=_FailingSender(),
        max_attempts=3,
        base_backoff_seconds=60,
    )
    assert r3["failed"] == 1
    conf2.refresh_from_db()
    assert conf2.status == NotificationStatus.FAILED
    assert conf2.attempts == 3


@pytest.mark.django_db
@freeze_time("2026-12-07T04:00:00Z")  # Monday 09:30 IST
def test_reports_csv_export_formula_injection_audit_and_permissions(
    django_assert_max_num_queries,
):
    admin_user = _make_verified_staff("admin.r@hms.local", ROLE_HOSPITAL_ADMIN, "Admin Reports")
    recep_user = _make_verified_staff("recep.r@hms.local", ROLE_RECEPTIONIST, "Recep Reports")
    doc_user, doctor, dept = _setup_doctor(
        "doc.r@hms.local", "Rohan Verma", "Neurology", "REG-P7-RPT"
    )
    _, doctor2, dept2 = _setup_doctor(
        "doc2.r@hms.local", "Sneha Iyer", "Dermatology", "REG-P7-RPT2"
    )

    # Patient name deliberately starts with '=' to verify formula injection protection in CSV!
    formula_pat = create_patient_profile(
        name="=CMD('calc')",
        phone="+919900001111",
        email="formula@example.com",
    )
    p2 = _make_patient("p2.r@example.com", "+12345678")
    p3 = _make_patient("p3.r@example.com", "Normal Patient")

    # 3 appointments with doctor1 (1 completed, 1 cancelled, 1 no-show) + 1 scheduled with doctor2
    a_comp = book_appointment(
        patient=formula_pat,
        doctor=doctor,
        start_at=datetime(2026, 12, 7, 9, 30, tzinfo=IST),
        source=BookingSource.WALK_IN,
        reason="SECRET_REASON_CLINICAL",
    )
    checkin_appointment(appointment=a_comp, actor=recep_user)
    start_consultation(appointment=a_comp, actor=doc_user)
    note = save_visit_note_draft(
        appointment=a_comp,
        doctor_user=doc_user,
        diagnosis="CONFIDENTIAL_DIAGNOSIS",
    )
    finalise_visit_note(visit_note=note, doctor_user=doc_user)
    complete_consultation(appointment=a_comp, actor=doc_user)

    a_canc = book_appointment(
        patient=p2,
        doctor=doctor,
        start_at=datetime(2026, 12, 14, 10, 0, tzinfo=IST),
        source=BookingSource.PHONE,
    )
    cancel_appointment(appointment=a_canc, actor=recep_user, reason="Patient busy")

    a_ns = book_appointment(
        patient=p3,
        doctor=doctor,
        start_at=datetime(2026, 12, 7, 9, 0, tzinfo=IST),
        source=BookingSource.WALK_IN,
        now=datetime(2026, 12, 7, 8, 55, tzinfo=IST),
    )
    mark_noshow_appointment(appointment=a_ns, actor=recep_user)

    book_appointment(
        patient=p3,
        doctor=doctor2,
        start_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p3.user,
    )

    # Unit check on sanitize_csv_cell
    assert sanitize_csv_cell("=1+1") == "'=1+1"
    assert sanitize_csv_cell("+cmd") == "'+cmd"
    assert sanitize_csv_cell("-2+3") == "'-2+3"
    assert sanitize_csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert sanitize_csv_cell("\t=1") == "'\t=1"
    assert sanitize_csv_cell("  =2") == "'  =2"
    assert sanitize_csv_cell("Asha") == "Asha"

    # Non-admins cannot view reports, export CSV, or view audit logs
    reports_url = reverse("staffportal:admin_reports")
    export_url = reverse("staffportal:admin_reports_export")
    audit_url = reverse("staffportal:admin_audit_logs")

    for non_admin in (recep_user, doc_user):
        c = _login_staff(non_admin)
        assert c.get(reports_url).status_code == 403
        assert c.post(export_url, data={}).status_code == 403
        assert c.get(audit_url).status_code == 403

    pat_client = Client()
    pat_client.force_login(p3.user)
    assert pat_client.get(reports_url).status_code == 403
    assert pat_client.post(export_url, data={}).status_code == 403
    assert pat_client.get(audit_url).status_code == 403

    # Hospital Admin views filtered report (bounded queries, no N+1)
    admin_client = _login_staff(admin_user)
    with django_assert_max_num_queries(18):
        rpt_resp = admin_client.get(reports_url + f"?department={dept.id}")
        assert rpt_resp.status_code == 200
    metrics = rpt_resp.context["metrics"]
    assert metrics["total"] == 3
    assert metrics["completed"] == 1
    assert metrics["cancelled"] == 1
    assert metrics["no_show"] == 1
    assert metrics["cancellation_rate"] == 33.3
    assert metrics["noshow_rate"] == 33.3

    # Export CSV via POST; GET is rejected (405)
    assert admin_client.get(export_url).status_code == 405
    csv_resp = admin_client.post(export_url, data={"department": str(dept.id)})
    assert csv_resp.status_code == 200
    assert csv_resp["Content-Type"].startswith("text/csv")
    csv_text = csv_resp.content.decode("utf-8")
    assert "CONFIDENTIAL_DIAGNOSIS" not in csv_text
    assert "SECRET_REASON_CLINICAL" not in csv_text
    parsed_rows = list(csv.reader(io.StringIO(csv_text)))
    assert len(parsed_rows) == 4  # header + 3 rows
    exported_names = [row[7] for row in parsed_rows[1:]]
    assert "'=CMD('calc')" in exported_names
    assert "'+12345678" in exported_names
    assert AuditLog.objects.filter(actor=admin_user, action=AuditAction.DATA_EXPORTED).exists()

    # Also verify date-range, status, source report filters and actor/object_type audit filters
    filtered_rpt = admin_client.get(
        reports_url
        + f"?start_date=2026-12-07&end_date=2026-12-07&doctor={doctor.id}"
        + f"&status={AppointmentStatus.COMPLETED}&source={BookingSource.WALK_IN}"
    )
    assert filtered_rpt.status_code == 200
    assert filtered_rpt.context["metrics"]["total"] == 1

    # Audit log viewer works, filters properly, avoids N+1
    with django_assert_max_num_queries(15):
        audit_resp = admin_client.get(
            audit_url
            + f"?action={AuditAction.DATA_EXPORTED}&object_type=AppointmentReportCSV"
            + "&actor=admin.r@hms.local&start_date=2026-12-07&end_date=2026-12-07"
        )
        assert audit_resp.status_code == 200
    assert len(audit_resp.context["page_obj"].object_list) == 1
