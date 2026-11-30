"""Phase 6 tests: reception, doctor consultation/notes, admin staff & role matrix."""

from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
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
from apps.appointments.models import Appointment, AppointmentEvent, AppointmentStatus, BookingSource
from apps.appointments.services import book_appointment
from apps.audit.models import AuditAction, AuditLog
from apps.directory.services import create_department, create_doctor_profile
from apps.patients.models import PatientProfile
from apps.patients.services import create_patient_profile
from apps.records.models import NoteAmendment, PrescriptionItem, VisitNote
from apps.records.selectors import list_visible_visit_notes_for_doctor
from apps.records.services import finalise_visit_note, save_visit_note_draft
from apps.scheduling.models import ExceptionType, Weekday
from apps.scheduling.services import (
    add_weekly_schedule,
    create_schedule_exception,
    review_schedule_exception,
)

User = get_user_model()
IST = ZoneInfo("Asia/Kolkata")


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
    resp = client.post(
        reverse("accounts:login"),
        data={"email": user.email, "password": "StrongPassword!123"},
    )
    assert resp.status_code == 302
    dev = TOTPDevice.objects.get(user=user, confirmed=True)
    totp = TOTP(dev.bin_key, step=dev.step, t0=dev.t0, digits=dev.digits)
    verify_resp = client.post(
        reverse("accounts:2fa_verify"),
        data={"code": f"{totp.token():06d}"},
    )
    assert verify_resp.status_code == 302
    return client


def _make_verified_patient(email: str, full_name: str = "Online Patient"):
    user = User.objects.create_user(
        email=email,
        password="StrongPassword!123",
        full_name=full_name,
        email_verified_at=datetime(2026, 12, 1, 8, 0, tzinfo=IST),
    )
    group, _ = Group.objects.get_or_create(name=ROLE_PATIENT)
    user.groups.add(group)
    profile = create_patient_profile(
        name=full_name,
        phone="+919800001111",
        email=email,
        user=user,
    )
    return user, profile


def _setup_doctor_with_monday_schedule(email: str, full_name: str, reg: str):
    dept = create_department(name=f"General Medicine {reg}")
    doc_user = _make_verified_staff(email, ROLE_DOCTOR, full_name=full_name)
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
        end_time=time(12, 0),
    )
    return doc_user, doctor


@pytest.mark.django_db
@freeze_time("2026-12-07T04:00:00Z")  # Monday 2026-12-07 09:30 IST
def test_full_visit_from_reception_booking_to_finalised_note_and_amendment():
    recep_user = _make_verified_staff("recep1@hms.local", ROLE_RECEPTIONIST, "Riya Reception")
    doc_user, doctor = _setup_doctor_with_monday_schedule(
        "dr.one@hms.local", "Arjun Rao", "REG-P6-01"
    )

    recep_client = _login_staff(recep_user)
    home_resp = recep_client.get(reverse("staffportal:home"))
    assert home_resp.status_code == 200
    assert "Reception Operations" in home_resp.content.decode()

    # 1. Reception registers walk-in patient with allergies and NO email
    reg_resp = recep_client.post(
        reverse("staffportal:reception_patient_register"),
        data={
            "name": "Kiran Walkin",
            "phone": "+919911223344",
            "email": "",
            "allergies": "Penicillin anaphylaxis",
            "blood_group": "O+",
        },
        follow=True,
    )
    assert reg_resp.status_code == 200
    patient = PatientProfile.objects.get(name="Kiran Walkin")
    assert "No email address on file" in reg_resp.content.decode()

    # Edit demographics + HTMX slot refresh
    edit_pat_resp = recep_client.post(
        reverse("staffportal:reception_patient_edit", kwargs={"patient_id": patient.id}),
        data={
            "name": "Kiran Walkin",
            "phone": "+919911223399",
            "email": "",
            "allergies": "Penicillin anaphylaxis",
            "blood_group": "O+",
        },
        follow=True,
    )
    assert edit_pat_resp.status_code == 200
    patient.refresh_from_db()
    assert patient.phone == "+919911223399"

    htmx_slots_resp = recep_client.get(
        reverse("staffportal:reception_book_slots", kwargs={"patient_id": patient.id})
        + f"?doctor={doctor.id}&date=2026-12-07"
    )
    assert htmx_slots_resp.status_code == 200
    assert "09:30" in htmx_slots_resp.content.decode()

    # 2. Reception books walk-in slot currently in progress (09:30 IST)
    slot_start = datetime(2026, 12, 7, 9, 30, tzinfo=IST)
    book_resp = recep_client.post(
        reverse("staffportal:reception_book", kwargs={"patient_id": patient.id}),
        data={
            "doctor": str(doctor.id),
            "date": "2026-12-07",
            "slot_start": slot_start.isoformat(),
            "source": BookingSource.WALK_IN,
            "reason": "Fever and sore throat",
        },
        follow=True,
    )
    assert book_resp.status_code == 200
    appt = Appointment.objects.get(patient=patient)
    assert appt.status == AppointmentStatus.SCHEDULED
    assert appt.source == BookingSource.WALK_IN

    # 3. Reception checks patient in from daily queue
    checkin_resp = recep_client.post(
        reverse("staffportal:reception_checkin", kwargs={"appointment_id": appt.id}),
        follow=True,
    )
    assert checkin_resp.status_code == 200
    appt.refresh_from_db()
    assert appt.status == AppointmentStatus.CHECKED_IN

    # 4. Doctor logs in, opens today's list & consultation screen, checks allergy alert
    doc_client = _login_staff(doc_user)
    today_resp = doc_client.get(reverse("staffportal:doctor_today"))
    assert today_resp.status_code == 200
    assert "Kiran Walkin" in today_resp.content.decode()

    consult_url = reverse("staffportal:doctor_consultation", kwargs={"appointment_id": appt.id})
    consult_resp = doc_client.get(consult_url)
    assert consult_resp.status_code == 200
    assert "Penicillin anaphylaxis" in consult_resp.content.decode()

    # 5. Start consultation
    start_resp = doc_client.post(
        reverse("staffportal:doctor_start_consultation", kwargs={"appointment_id": appt.id}),
        follow=True,
    )
    assert start_resp.status_code == 200
    appt.refresh_from_db()
    assert appt.status == AppointmentStatus.IN_CONSULTATION

    # Cannot complete before note is finalised
    premature_complete = doc_client.post(
        reverse("staffportal:doctor_complete_consultation", kwargs={"appointment_id": appt.id}),
        follow=True,
    )
    assert premature_complete.status_code == 200
    appt.refresh_from_db()
    assert appt.status == AppointmentStatus.IN_CONSULTATION

    # 6. Save draft note & add prescription
    doc_client.post(
        reverse("staffportal:doctor_save_note", kwargs={"appointment_id": appt.id}),
        data={
            "symptoms": "High fever for 2 days",
            "diagnosis": "Viral pharyngitis",
            "clinical_notes": "Throat erythematous, no exudate",
            "advice": "Hydration and rest",
            "follow_up_date": "2026-12-10",
        },
        follow=True,
    )
    doc_client.post(
        reverse("staffportal:doctor_add_prescription", kwargs={"appointment_id": appt.id}),
        data={
            "medicine": "Paracetamol 500mg",
            "dose": "1 tablet",
            "frequency": "TID",
            "duration": "3 days",
            "instructions": "After food",
        },
        follow=True,
    )
    note = VisitNote.objects.get(appointment=appt)
    assert note.is_finalised is False
    assert PrescriptionItem.objects.filter(visit_note=note).count() == 1

    # 7. Finalise note, complete consultation
    doc_client.post(
        reverse("staffportal:doctor_finalise_note", kwargs={"appointment_id": appt.id}),
        follow=True,
    )
    note.refresh_from_db()
    assert note.is_finalised is True

    doc_client.post(
        reverse("staffportal:doctor_complete_consultation", kwargs={"appointment_id": appt.id}),
        follow=True,
    )
    appt.refresh_from_db()
    assert appt.status == AppointmentStatus.COMPLETED

    # 8. Attempted edit after finalisation is blocked; amendment works & is audited
    doc_client.post(
        reverse("staffportal:doctor_save_note", kwargs={"appointment_id": appt.id}),
        data={"diagnosis": "Tampered diagnosis"},
        follow=True,
    )
    note.refresh_from_db()
    assert note.diagnosis == "Viral pharyngitis"

    doc_client.post(
        reverse("staffportal:doctor_amend_note", kwargs={"appointment_id": appt.id}),
        data={"text": "Addendum: throat swab negative.", "reason": "Lab result arrived"},
        follow=True,
    )
    assert NoteAmendment.objects.filter(visit_note=note).count() == 1
    assert AuditLog.objects.filter(action=AuditAction.VISIT_NOTE_AMENDED).exists()


@pytest.mark.django_db
@freeze_time("2026-12-07T04:00:00Z")
def test_doctor_isolation_and_prior_visit_note_scoping():
    dept = create_department(name="Orthopedics")
    doc_a_user = _make_verified_staff("doca@hms.local", ROLE_DOCTOR, "Doctor Alpha")
    doc_a = create_doctor_profile(
        user=doc_a_user,
        department=dept,
        qualifications="MS Ortho",
        registration_number="REG-P6-A",
        consultation_fee=Decimal("600.00"),
    )
    add_weekly_schedule(
        doctor=doc_a,
        weekday=Weekday.MONDAY,
        start_time=time(9, 0),
        end_time=time(12, 0),
    )

    doc_b_user = _make_verified_staff("docb@hms.local", ROLE_DOCTOR, "Doctor Beta")
    doc_b = create_doctor_profile(
        user=doc_b_user,
        department=dept,
        qualifications="DNB Ortho",
        registration_number="REG-P6-B",
        consultation_fee=Decimal("650.00"),
    )
    add_weekly_schedule(
        doctor=doc_b,
        weekday=Weekday.MONDAY,
        start_time=time(9, 0),
        end_time=time(12, 0),
    )

    _, patient = _make_verified_patient("pat@example.com", "Patient One")
    appt_a = book_appointment(
        patient=patient,
        doctor=doc_a,
        start_at=datetime(2026, 12, 7, 11, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=patient.user,
    )
    note_a = save_visit_note_draft(
        appointment=appt_a,
        doctor_user=doc_a_user,
        diagnosis="Sprained ankle",
    )
    finalise_visit_note(visit_note=note_a, doctor_user=doc_a_user)

    doc_b_client = _login_staff(doc_b_user)

    # Doctor B gets 404 on every endpoint for Doctor A's appointment
    for url_name in (
        "staffportal:doctor_consultation",
        "staffportal:doctor_start_consultation",
        "staffportal:doctor_complete_consultation",
        "staffportal:doctor_save_note",
        "staffportal:doctor_add_prescription",
        "staffportal:doctor_finalise_note",
        "staffportal:doctor_amend_note",
    ):
        url = reverse(url_name, kwargs={"appointment_id": appt_a.id})
        resp = (
            doc_b_client.get(url)
            if url_name == "staffportal:doctor_consultation"
            else doc_b_client.post(url, data={})
        )
        assert resp.status_code == 404

    # Without an upcoming/active appointment, Doctor B cannot see Doctor A's note
    assert list(list_visible_visit_notes_for_doctor(patient=patient, doctor=doc_b)) == []

    # With an upcoming appointment with Doctor B, Doctor B CAN see prior finalised note
    appt_b = book_appointment(
        patient=patient,
        doctor=doc_b,
        start_at=datetime(2026, 12, 7, 11, 30, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=patient.user,
    )
    consult_b = doc_b_client.get(
        reverse("staffportal:doctor_consultation", kwargs={"appointment_id": appt_b.id})
    )
    assert consult_b.status_code == 200
    assert "Sprained ankle" in consult_b.content.decode()
    assert AuditLog.objects.filter(actor=doc_b_user, action=AuditAction.VISIT_NOTE_VIEWED).exists()


@pytest.mark.django_db
@freeze_time("2026-12-07T04:00:00Z")  # Monday 09:30 IST
def test_reception_queue_no_n_plus_1_overrides_reschedule_cancel_noshow(
    django_assert_max_num_queries,
):
    recep_user = _make_verified_staff("recep2@hms.local", ROLE_RECEPTIONIST, "Sam Reception")
    doc_user, doctor = _setup_doctor_with_monday_schedule(
        "dr.two@hms.local", "Meera Nair", "REG-P6-02"
    )
    recep_client = _login_staff(recep_user)

    # Create 4 patients and appointments so limits & pagination/queries are tested
    patients = []
    for idx in range(4):
        p = create_patient_profile(
            name=f"Walkin Patient {idx}",
            phone=f"+91981100000{idx}",
            email="" if idx == 0 else f"p{idx}@example.com",
            actor=recep_user,
        )
        patients.append(p)
        book_appointment(
            patient=p,
            doctor=doctor,
            start_at=datetime(2026, 12, 7, 9, 0, tzinfo=IST) + timedelta(minutes=15 * idx),
            source=BookingSource.WALK_IN,
            booked_by=recep_user,
            now=datetime(2026, 12, 7, 8, 55, tzinfo=IST),
        )

    # Verify queue & search query counts stay bounded (no N+1)
    with django_assert_max_num_queries(18):
        q_resp = recep_client.get(reverse("staffportal:reception_queue"))
        assert q_resp.status_code == 200

    with django_assert_max_num_queries(15):
        s_resp = recep_client.get(reverse("staffportal:reception_patients") + "?q=Walkin")
        assert s_resp.status_code == 200

    # Mark 09:00 appointment as No-Show (now is 09:30 -> >= 15 min past start)
    appt_0900 = Appointment.objects.get(patient=patients[0])
    noshow_resp = recep_client.post(
        reverse("staffportal:reception_noshow", kwargs={"appointment_id": appt_0900.id}),
        follow=True,
    )
    assert noshow_resp.status_code == 200
    appt_0900.refresh_from_db()
    assert appt_0900.status == AppointmentStatus.NO_SHOW

    # Patient 1 has 1 appointment on 2026-12-07 with doctor; second same-day needs override
    second_slot = datetime(2026, 12, 7, 11, 0, tzinfo=IST)
    blocked_resp = recep_client.post(
        reverse("staffportal:reception_book", kwargs={"patient_id": patients[1].id}),
        data={
            "doctor": str(doctor.id),
            "date": "2026-12-07",
            "slot_start": second_slot.isoformat(),
            "source": BookingSource.PHONE,
        },
    )
    assert blocked_resp.status_code == 200
    assert Appointment.objects.filter(patient=patients[1]).count() == 1

    override_resp = recep_client.post(
        reverse("staffportal:reception_book", kwargs={"patient_id": patients[1].id}),
        data={
            "doctor": str(doctor.id),
            "date": "2026-12-07",
            "slot_start": second_slot.isoformat(),
            "source": BookingSource.PHONE,
            "override_limits": "on",
            "override_reason": "Urgent follow-up authorised by HOD",
        },
        follow=True,
    )
    assert override_resp.status_code == 200
    assert Appointment.objects.filter(patient=patients[1]).count() == 2
    assert AuditLog.objects.filter(action=AuditAction.STAFF_OVERRIDE).exists()

    # Approve leave over 11:00..12:00 on 2026-12-07 -> needs_reschedule queue populated
    exc = create_schedule_exception(
        doctor=doctor,
        start_dt=datetime(2026, 12, 7, 10, 45, tzinfo=IST),
        end_dt=datetime(2026, 12, 7, 12, 0, tzinfo=IST),
        exception_type=ExceptionType.LEAVE,
        reason="Emergency ward round",
        actor=doc_user,
    )
    admin_user = _make_verified_staff("admin-q@hms.local", ROLE_HOSPITAL_ADMIN, "Admin Q")
    review_schedule_exception(exception=exc, approve=True, actor=admin_user)

    nr_resp = recep_client.get(reverse("staffportal:reception_needs_reschedule"))
    assert nr_resp.status_code == 200
    assert "Walkin Patient 1" in nr_resp.content.decode()

    # Reschedule with cut-off override to next Monday (also exercise HTMX slot partial)
    affected_appt = Appointment.objects.get(patient=patients[1], needs_reschedule=True)
    resched_htmx = recep_client.get(
        reverse(
            "staffportal:reception_reschedule_slots",
            kwargs={"appointment_id": affected_appt.id},
        )
        + "?date=2026-12-14"
    )
    assert resched_htmx.status_code == 200
    assert "09:00" in resched_htmx.content.decode()

    resched_resp = recep_client.post(
        reverse("staffportal:reception_reschedule", kwargs={"appointment_id": affected_appt.id}),
        data={
            "date": "2026-12-14",
            "slot_start": datetime(2026, 12, 14, 9, 0, tzinfo=IST).isoformat(),
            "override_cutoff": "on",
            "override_reason": "Doctor on emergency leave",
        },
        follow=True,
    )
    assert resched_resp.status_code == 200
    affected_appt.refresh_from_db()
    assert affected_appt.needs_reschedule is False
    assert affected_appt.start_at == datetime(2026, 12, 14, 9, 0, tzinfo=IST)

    # Cancel with cut-off override
    cancel_resp = recep_client.post(
        reverse("staffportal:reception_cancel", kwargs={"appointment_id": affected_appt.id}),
        data={
            "reason": "Patient requested cancellation",
            "override_cutoff": "on",
            "override_reason": "Phone verification complete",
        },
        follow=True,
    )
    assert cancel_resp.status_code == 200
    affected_appt.refresh_from_db()
    assert affected_appt.status == AppointmentStatus.CANCELLED
    assert AppointmentEvent.objects.filter(appointment=affected_appt).count() >= 3


@pytest.mark.django_db
@freeze_time("2026-12-07T04:00:00Z")
def test_manual_account_linking_rules_and_audit():
    recep_user = _make_verified_staff("recep3@hms.local", ROLE_RECEPTIONIST, "Recep Link")
    recep_client = _login_staff(recep_user)

    walkin = create_patient_profile(
        name="Walkin Rekha",
        phone="+919900112233",
        email="",
        actor=recep_user,
    )
    empty_online_user, empty_profile = _make_verified_patient(
        "rekha.online@example.com", "Rekha Online"
    )
    busy_online_user, busy_profile = _make_verified_patient(
        "busy.online@example.com", "Busy Online"
    )
    _, doctor = _setup_doctor_with_monday_schedule(
        "dr.link@hms.local", "Doctor Link", "REG-P6-LINK"
    )
    book_appointment(
        patient=busy_profile,
        doctor=doctor,
        start_at=datetime(2026, 12, 14, 10, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=busy_online_user,
    )

    # Attempting to link account that already has appointments is blocked
    link_url = reverse("staffportal:reception_patient_link", kwargs={"patient_id": walkin.id})
    fail_resp = recep_client.post(
        link_url,
        data={"online_user": str(busy_online_user.id)},
        follow=True,
    )
    assert fail_resp.status_code == 200
    walkin.refresh_from_db()
    assert walkin.user_id is None

    # Linking empty online account succeeds & deactivates old empty profile
    ok_resp = recep_client.post(
        link_url,
        data={"online_user": str(empty_online_user.id)},
        follow=True,
    )
    assert ok_resp.status_code == 200
    walkin.refresh_from_db()
    empty_profile.refresh_from_db()
    assert walkin.user_id == empty_online_user.id
    assert empty_profile.is_active is False
    assert empty_profile.user_id is None
    assert AuditLog.objects.filter(action=AuditAction.ACCOUNT_LINKED).exists()


@pytest.mark.django_db
@freeze_time("2026-12-07T04:00:00Z")
def test_admin_dashboard_staff_management_and_superuser_visit_note_audit():
    admin_user = _make_verified_staff("admin-p6@hms.local", ROLE_HOSPITAL_ADMIN, "Hospital Admin")
    admin_client = _login_staff(admin_user)

    dash_resp = admin_client.get(reverse("staffportal:admin_dashboard"))
    assert dash_resp.status_code == 200
    assert (
        "Today&#x27;s Appointments" in dash_resp.content.decode()
        or "Today" in dash_resp.content.decode()
    )

    # Create staff account via Hospital Admin screen
    create_resp = admin_client.post(
        reverse("staffportal:admin_staff_list"),
        data={
            "full_name": "New Receptionist",
            "email": "new.recep@hms.local",
            "phone": "+919822334455",
            "password1": "VeryStrongStaffPass!2026",
            "password2": "VeryStrongStaffPass!2026",
            "roles": [ROLE_RECEPTIONIST],
        },
        follow=True,
    )
    assert create_resp.status_code == 200
    created_staff = User.objects.get(email="new.recep@hms.local")
    assert created_staff.is_staff is True
    assert created_staff.groups.filter(name=ROLE_RECEPTIONIST).exists()

    # Update roles
    edit_url = reverse("staffportal:admin_staff_edit", kwargs={"user_id": created_staff.id})
    edit_resp = admin_client.post(
        edit_url,
        data={"roles": [ROLE_RECEPTIONIST, ROLE_DOCTOR], "is_active": "on"},
        follow=True,
    )
    assert edit_resp.status_code == 200
    assert set(created_staff.groups.values_list("name", flat=True)) == {
        ROLE_RECEPTIONIST,
        ROLE_DOCTOR,
    }
    assert AuditLog.objects.filter(
        action=AuditAction.ROLE_CHANGED, object_id=str(created_staff.id)
    ).exists()

    # Cannot deactivate self
    self_edit_resp = admin_client.post(
        reverse("staffportal:admin_staff_edit", kwargs={"user_id": admin_user.id}),
        data={"roles": [ROLE_HOSPITAL_ADMIN]},
    )
    assert self_edit_resp.status_code == 200
    admin_user.refresh_from_db()
    assert admin_user.is_active is True

    # Superuser viewing VisitNote in Django Admin is audited
    doc_user, doctor = _setup_doctor_with_monday_schedule(
        "dr.su@hms.local", "Doctor SU", "REG-P6-SU"
    )
    _, patient = _make_verified_patient("su-pat@example.com", "SU Patient")
    appt = book_appointment(
        patient=patient,
        doctor=doctor,
        start_at=datetime(2026, 12, 14, 9, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=patient.user,
    )
    note = save_visit_note_draft(appointment=appt, doctor_user=doc_user, diagnosis="Observation")

    su = User.objects.create_superuser(
        email="root@hms.local",
        password="StrongPassword!123",
        full_name="Root Admin",
    )
    su_client = Client()
    su_client.force_login(su)
    admin_note_url = reverse("admin:records_visitnote_change", args=[note.id])
    su_resp = su_client.get(admin_note_url)
    assert su_resp.status_code == 200
    assert AuditLog.objects.filter(
        actor=su,
        action=AuditAction.VISIT_NOTE_VIEWED,
        object_id=str(note.id),
    ).exists()


@pytest.mark.django_db
@freeze_time("2026-12-07T04:00:00Z")
def test_phase6_role_matrix_enforced_server_side():
    patient_user, patient = _make_verified_patient("rm-pat@example.com", "Matrix Patient")
    recep_user = _make_verified_staff("rm-recep@hms.local", ROLE_RECEPTIONIST, "Matrix Recep")
    doc_user, doctor = _setup_doctor_with_monday_schedule(
        "rm-doc@hms.local", "Matrix Doc", "REG-P6-RM"
    )
    admin_user = _make_verified_staff("rm-admin@hms.local", ROLE_HOSPITAL_ADMIN, "Matrix Admin")

    appt = book_appointment(
        patient=patient,
        doctor=doctor,
        start_at=datetime(2026, 12, 14, 9, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=patient_user,
    )

    reception_urls = [
        reverse("staffportal:reception_queue"),
        reverse("staffportal:reception_needs_reschedule"),
        reverse("staffportal:reception_patients"),
        reverse("staffportal:reception_patient_register"),
        reverse("staffportal:patient_detail", kwargs={"patient_id": patient.id}),
        reverse("staffportal:reception_book", kwargs={"patient_id": patient.id}),
        reverse("staffportal:reception_reschedule", kwargs={"appointment_id": appt.id}),
        reverse("staffportal:reception_cancel", kwargs={"appointment_id": appt.id}),
    ]
    doctor_urls = [
        reverse("staffportal:doctor_today"),
        reverse("staffportal:doctor_consultation", kwargs={"appointment_id": appt.id}),
    ]
    admin_urls = [
        reverse("staffportal:admin_dashboard"),
        reverse("staffportal:admin_staff_list"),
        reverse("staffportal:admin_staff_edit", kwargs={"user_id": recep_user.id}),
    ]

    # Anonymous -> redirect to login
    anon = Client()
    for url in reception_urls + doctor_urls + admin_urls:
        assert anon.get(url).status_code == 302

    # Patient -> 403 everywhere in staff portal
    pat_client = Client()
    pat_client.force_login(patient_user)
    for url in reception_urls + doctor_urls + admin_urls:
        assert pat_client.get(url).status_code == 403

    # Receptionist -> 200 on reception, 403 on doctor & admin
    recep_client = _login_staff(recep_user)
    for url in reception_urls:
        assert recep_client.get(url).status_code == 200
    for url in doctor_urls + admin_urls:
        assert recep_client.get(url).status_code == 403

    # Doctor -> 200 on doctor, 403 on reception & admin
    doc_client = _login_staff(doc_user)
    for url in doctor_urls:
        assert doc_client.get(url).status_code == 200
    for url in reception_urls + admin_urls:
        assert doc_client.get(url).status_code == 403

    # Hospital Admin -> 200 on reception & admin, 403 on doctor clinical screens
    admin_client = _login_staff(admin_user)
    for url in reception_urls + admin_urls:
        assert admin_client.get(url).status_code == 200
    for url in doctor_urls:
        assert admin_client.get(url).status_code == 403
