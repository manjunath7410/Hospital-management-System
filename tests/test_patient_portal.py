"""Phase 5 tests: full patient portal flow, HTMX + non-JS fallback, Patient A vs B isolation."""

import re
from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse
from freezegun import freeze_time

from apps.accounts.roles import (
    ROLE_DOCTOR,
    ROLE_HOSPITAL_ADMIN,
    ROLE_PATIENT,
    ROLE_RECEPTIONIST,
)
from apps.appointments.models import Appointment, AppointmentStatus, BookingSource
from apps.appointments.services import (
    book_appointment,
    checkin_appointment,
    complete_consultation,
    start_consultation,
)
from apps.audit.models import AuditAction, AuditLog
from apps.directory.services import create_department, create_doctor_profile
from apps.patients.services import create_patient_profile
from apps.records.services import (
    add_note_amendment,
    add_prescription_item,
    finalise_visit_note,
    save_visit_note_draft,
)
from apps.scheduling.services import add_weekly_schedule

User = get_user_model()
IST = ZoneInfo("Asia/Kolkata")


def _make_doctor(email="p5_doc@example.com", reg="P5-100"):
    doc_user = User.objects.create_user(
        email=email,
        password="StrongPassword!123",
        full_name="Asha Nair",
        is_staff=True,
    )
    dept = create_department(name=f"Cardiology-{reg}")
    doc = create_doctor_profile(
        user=doc_user,
        department=dept,
        qualifications="MBBS, MD",
        registration_number=reg,
        consultation_fee=Decimal("650.00"),
        slot_length_minutes=30,
    )
    # Monday & Tuesday 09:00-12:00 IST
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
    add_weekly_schedule(doctor=doc, weekday=1, start_time=time(9, 0), end_time=time(12, 0))
    return doc


def _make_patient_user(email="p5_pat@example.com", verified=True):
    user = User.objects.create_user(
        email=email, password="StrongPassword!123", full_name=f"Patient {email}"
    )
    g, _ = Group.objects.get_or_create(name=ROLE_PATIENT)
    user.groups.add(g)
    if verified:
        user.mark_email_verified()
    profile = create_patient_profile(
        name=user.full_name, phone="9876543210", email=user.email, user=user
    )
    return user, profile


@pytest.mark.django_db
def test_end_to_end_patient_portal_register_book_reschedule_cancel():
    doc = _make_doctor()
    # Frozen clock: Thursday 2026-12-10 09:00 IST; booking Monday 2026-12-14
    with freeze_time(datetime(2026, 12, 10, 9, 0, tzinfo=IST)):
        client = Client()
        mail.outbox.clear()

        # 1. Register
        reg_resp = client.post(
            reverse("accounts:register"),
            data={
                "full_name": "Rohan Kulkarni",
                "email": "rohan.k@example.com",
                "phone": "9812345678",
                "password1": "StrongPatientPass!99",
                "password2": "StrongPatientPass!99",
            },
        )
        assert reg_resp.status_code == 302
        verify_path = re.search(r"(/verify-email/[^\s]+)", mail.outbox[0].body).group(1)
        assert client.get(verify_path).status_code == 200

        # 2. Login
        login_resp = client.post(
            reverse("accounts:login"),
            data={"email": "rohan.k@example.com", "password": "StrongPatientPass!99"},
        )
        assert login_resp.status_code == 302

        # 3. HTMX slots endpoint + standard non-JS page request both work
        htmx_resp = client.get(
            reverse("portal:book_slots", kwargs={"doctor_id": doc.id}),
            data={"date": "2026-12-14"},
            HTTP_HX_REQUEST="true",
        )
        assert htmx_resp.status_code == 200
        assert b"09:00" in htmx_resp.content

        page_resp = client.get(
            reverse("portal:book_select", kwargs={"doctor_id": doc.id}),
            data={"date": "2026-12-14"},
        )
        assert page_resp.status_code == 200
        assert b"09:00" in page_resp.content

        # 4. Step 1 -> Review screen
        slot1_iso = datetime(2026, 12, 14, 9, 0, tzinfo=IST).isoformat()
        review_resp = client.post(
            reverse("portal:book_select", kwargs={"doctor_id": doc.id}),
            data={"date": "2026-12-14", "slot_start": slot1_iso, "reason": "Annual checkup"},
        )
        assert review_resp.status_code == 200
        assert b"Review &amp; Confirm Appointment" in review_resp.content
        idemp_match = re.search(
            r'name="idempotency_key"\s+value="([a-f0-9]+)"', review_resp.content.decode()
        )
        assert idemp_match is not None
        idemp_key = idemp_match.group(1)

        # 5. Confirm booking (and verify double-submit creates only 1 appointment)
        confirm_url = reverse("portal:book_confirm", kwargs={"doctor_id": doc.id})
        confirm_payload = {
            "slot_start": slot1_iso,
            "reason": "Annual checkup",
            "idempotency_key": idemp_key,
        }
        confirm_resp = client.post(confirm_url, data=confirm_payload)
        assert confirm_resp.status_code == 302
        confirm_dup = client.post(confirm_url, data=confirm_payload)
        assert confirm_dup.status_code == 302
        assert Appointment.objects.count() == 1

        appt = Appointment.objects.first()
        # Hospital time (09:00 IST) displayed on dashboard & detail (not 03:30 UTC!)
        dash_resp = client.get(reverse("portal:dashboard"))
        assert dash_resp.status_code == 200
        assert b"09:00" in dash_resp.content

        detail_resp = client.get(
            reverse("portal:appointment_detail", kwargs={"appointment_id": appt.id})
        )
        assert detail_resp.status_code == 200
        assert appt.ref_code.encode() in detail_resp.content
        assert b"09:00" in detail_resp.content

        # 6. Reschedule via HTMX slots + POST
        resch_htmx = client.get(
            reverse("portal:reschedule_slots", kwargs={"appointment_id": appt.id}),
            data={"date": "2026-12-15"},
            HTTP_HX_REQUEST="true",
        )
        assert resch_htmx.status_code == 200
        assert b"10:30" in resch_htmx.content

        slot2_iso = datetime(2026, 12, 15, 10, 30, tzinfo=IST).isoformat()
        resch_post = client.post(
            reverse("portal:reschedule", kwargs={"appointment_id": appt.id}),
            data={"date": "2026-12-15", "slot_start": slot2_iso},
        )
        assert resch_post.status_code == 302
        appt.refresh_from_db()
        assert appt.start_at.astimezone(IST).time() == time(10, 30)

        # 7. Cancel appointment (POST only)
        assert (
            client.get(reverse("portal:cancel", kwargs={"appointment_id": appt.id})).status_code
            == 405
        )
        cancel_resp = client.post(
            reverse("portal:cancel", kwargs={"appointment_id": appt.id}),
            data={"reason": "Travel conflict"},
        )
        assert cancel_resp.status_code == 302
        appt.refresh_from_db()
        assert appt.status == AppointmentStatus.CANCELLED


@pytest.mark.django_db
def test_patient_a_cannot_read_or_modify_patient_b_including_htmx():
    doc = _make_doctor(email="iso_doc@example.com", reg="ISO-1")
    user_a, _ = _make_patient_user("pat_a@example.com", verified=True)
    user_b, prof_b = _make_patient_user("pat_b@example.com", verified=True)

    book_now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)
    appt_b = book_appointment(
        patient=prof_b,
        doctor=doc,
        start_at=datetime(2026, 12, 14, 9, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=user_b,
        now=book_now,
    )

    client_a = Client()
    client_a.force_login(user_a)

    # Every single endpoint scoped to Patient B's appointment returns 404 to Patient A
    assert (
        client_a.get(
            reverse("portal:appointment_detail", kwargs={"appointment_id": appt_b.id})
        ).status_code
        == 404
    )
    assert (
        client_a.get(reverse("portal:reschedule", kwargs={"appointment_id": appt_b.id})).status_code
        == 404
    )
    assert (
        client_a.get(
            reverse("portal:reschedule_slots", kwargs={"appointment_id": appt_b.id}),
            data={"date": "2026-12-14"},
            HTTP_HX_REQUEST="true",
        ).status_code
        == 404
    )
    assert (
        client_a.post(
            reverse("portal:reschedule", kwargs={"appointment_id": appt_b.id}),
            data={
                "date": "2026-12-14",
                "slot_start": datetime(2026, 12, 14, 10, 0, tzinfo=IST).isoformat(),
            },
        ).status_code
        == 404
    )
    assert (
        client_a.post(
            reverse("portal:cancel", kwargs={"appointment_id": appt_b.id}),
            data={"reason": "Attempted takeover"},
        ).status_code
        == 404
    )
    assert (
        client_a.get(reverse("portal:visit_note", kwargs={"appointment_id": appt_b.id})).status_code
        == 404
    )
    assert (
        client_a.get(
            reverse("portal:prescription_print", kwargs={"appointment_id": appt_b.id})
        ).status_code
        == 404
    )

    appt_b.refresh_from_db()
    assert appt_b.status == AppointmentStatus.SCHEDULED


@pytest.mark.django_db
def test_finalised_visit_note_and_printable_prescription_visibility():
    doc = _make_doctor(email="note_doc@example.com", reg="NOTE-1")
    user_p, prof_p = _make_patient_user("note_pat@example.com", verified=True)
    rec = User.objects.create_user(
        email="note_rec@example.com", password="StrongPassword!123", full_name="Rec", is_staff=True
    )
    g_rec, _ = Group.objects.get_or_create(name=ROLE_RECEPTIONIST)
    rec.groups.add(g_rec)

    book_now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)
    appt_time = datetime(2026, 12, 14, 9, 0, tzinfo=IST)
    appt = book_appointment(
        patient=prof_p,
        doctor=doc,
        start_at=appt_time,
        source=BookingSource.ONLINE,
        booked_by=user_p,
        now=book_now,
    )
    appt = checkin_appointment(appointment=appt, actor=rec, now=appt_time)
    appt = start_consultation(appointment=appt, actor=doc.user)
    note = save_visit_note_draft(
        appointment=appt,
        doctor_user=doc.user,
        symptoms="Headache",
        diagnosis="Tension headache",
        advice="Hydration",
    )
    add_prescription_item(
        visit_note=note,
        doctor_user=doc.user,
        medicine="Ibuprofen 400mg",
        dose="1 tab",
        frequency="SOS",
        duration="2 days",
    )

    client = Client()
    client.force_login(user_p)

    # Draft visit note is NOT readable by patient (returns 404)
    assert (
        client.get(reverse("portal:visit_note", kwargs={"appointment_id": appt.id})).status_code
        == 404
    )
    assert (
        client.get(
            reverse("portal:prescription_print", kwargs={"appointment_id": appt.id})
        ).status_code
        == 404
    )

    note = finalise_visit_note(visit_note=note, doctor_user=doc.user)
    add_note_amendment(
        visit_note=note, author=doc.user, text="Follow up if persistent", reason="Addendum"
    )
    complete_consultation(appointment=appt, actor=doc.user)

    note_resp = client.get(reverse("portal:visit_note", kwargs={"appointment_id": appt.id}))
    assert note_resp.status_code == 200
    assert b"Tension headache" in note_resp.content
    assert b"Ibuprofen 400mg" in note_resp.content
    assert b"Follow up if persistent" in note_resp.content

    print_resp = client.get(
        reverse("portal:prescription_print", kwargs={"appointment_id": appt.id})
    )
    assert print_resp.status_code == 200
    assert b"Ibuprofen 400mg" in print_resp.content
    assert b"js-print-btn" in print_resp.content
    assert (
        AuditLog.objects.filter(
            action=AuditAction.VISIT_NOTE_VIEWED, actor=user_p, object_id=str(note.id)
        ).count()
        == 2
    )


@pytest.mark.django_db
def test_booking_conflict_recovery_and_rate_limit():
    doc = _make_doctor(email="conf_doc@example.com", reg="CONF-1")
    user1, prof1 = _make_patient_user("conf_p1@example.com", verified=True)
    user2, prof2 = _make_patient_user("conf_p2@example.com", verified=True)

    with freeze_time(datetime(2026, 12, 10, 9, 0, tzinfo=IST)):
        slot_dt = datetime(2026, 12, 14, 9, 0, tzinfo=IST)
        # Patient 2 grabs the slot after Patient 1 loaded the confirm screen
        book_appointment(
            patient=prof2,
            doctor=doc,
            start_at=slot_dt,
            source=BookingSource.ONLINE,
            booked_by=user2,
        )

        client1 = Client()
        client1.force_login(user1)
        resp = client1.post(
            reverse("portal:book_confirm", kwargs={"doctor_id": doc.id}),
            data={
                "slot_start": slot_dt.isoformat(),
                "reason": "Checkup",
                "idempotency_key": "unique-key-1",
            },
        )
        # Friendly error + fresh slots shown, never 500
        assert resp.status_code == 200
        assert b"was just taken" in resp.content

        # Booking rate limit check
        cache.clear()
        with override_settings(
            RATELIMIT_ENABLED=True, RATELIMIT_BOOKING_LIMIT=1, RATELIMIT_BOOKING_WINDOW=60
        ):
            r1 = client1.post(
                reverse("portal:book_confirm", kwargs={"doctor_id": doc.id}),
                data={
                    "slot_start": datetime(2026, 12, 14, 9, 30, tzinfo=IST).isoformat(),
                    "reason": "",
                    "idempotency_key": "rl-key-1",
                },
            )
            assert r1.status_code == 302
            r2 = client1.post(
                reverse("portal:book_confirm", kwargs={"doctor_id": doc.id}),
                data={
                    "slot_start": datetime(2026, 12, 14, 10, 0, tzinfo=IST).isoformat(),
                    "reason": "",
                    "idempotency_key": "rl-key-2",
                },
            )
            assert r2.status_code == 429
        cache.clear()


@pytest.mark.django_db
def test_phase5_role_matrix_on_patient_booking_and_appointment_urls():
    doc = _make_doctor(email="rm5_doc@example.com", reg="RM5-1")
    user_p, prof_p = _make_patient_user("rm5_pat@example.com", verified=True)
    appt = book_appointment(
        patient=prof_p,
        doctor=doc,
        start_at=datetime(2026, 12, 14, 9, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=user_p,
        now=datetime(2026, 12, 10, 9, 0, tzinfo=IST),
    )

    protected_urls = [
        reverse("portal:book_select", kwargs={"doctor_id": doc.id}),
        reverse("portal:book_slots", kwargs={"doctor_id": doc.id}),
        reverse("portal:appointment_list"),
        reverse("portal:appointment_detail", kwargs={"appointment_id": appt.id}),
        reverse("portal:reschedule", kwargs={"appointment_id": appt.id}),
        reverse("portal:reschedule_slots", kwargs={"appointment_id": appt.id}),
        reverse("portal:visit_note", kwargs={"appointment_id": appt.id}),
        reverse("portal:prescription_print", kwargs={"appointment_id": appt.id}),
    ]

    anon = Client()
    for url in protected_urls:
        r = anon.get(url)
        assert r.status_code == 302
        assert reverse("accounts:login") in r.url

    # Staff roles (receptionist, doctor, hospital admin) cannot use patient portal routes (403)
    for role in (ROLE_RECEPTIONIST, ROLE_DOCTOR, ROLE_HOSPITAL_ADMIN):
        u = User.objects.create_user(
            email=f"rm5_{role}@example.com",
            password="StrongPassword!123",
            full_name=role,
            is_staff=True,
        )
        g, _ = Group.objects.get_or_create(name=role)
        u.groups.add(g)
        c = Client()
        c.force_login(u)
        for url in protected_urls:
            assert c.get(url).status_code == 403
