"""Comprehensive Phase 4 tests: PostgreSQL constraints, concurrency, status workflow, and outbox."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connections, transaction
from django.http import Http404
from django.test import RequestFactory, TransactionTestCase

from apps.accounts.roles import ROLE_DOCTOR, ROLE_RECEPTIONIST
from apps.appointments.admin import AppointmentAdmin, AppointmentEventAdmin
from apps.appointments.exceptions import (
    BookingRuleViolation,
    InvalidStatusTransition,
    SlotUnavailableError,
)
from apps.appointments.models import (
    Appointment,
    AppointmentEvent,
    AppointmentStatus,
    BookingSource,
)
from apps.appointments.selectors import (
    get_appointment_for_patient,
    get_appointment_for_staff,
    get_available_slots_for_doctor_and_date,
    list_appointments_for_patient,
    list_needs_reschedule_appointments,
)
from apps.appointments.services import (
    book_appointment,
    cancel_appointment,
    checkin_appointment,
    complete_consultation,
    mark_noshow_appointment,
    reschedule_appointment,
    start_consultation,
)
from apps.audit.models import AuditAction, AuditLog
from apps.directory.services import create_doctor_profile
from apps.notifications.models import NotificationOutbox, NotificationStatus, NotificationType
from apps.patients.services import create_patient_profile
from apps.records.admin import VisitNoteAdmin
from apps.records.models import VisitNote
from apps.records.services import (
    add_note_amendment,
    add_prescription_item,
    finalise_visit_note,
    save_visit_note_draft,
)
from apps.scheduling.models import ExceptionType
from apps.scheduling.services import (
    add_weekly_schedule,
    create_holiday,
    create_schedule_exception,
    remove_weekly_schedule,
    review_schedule_exception,
)

User = get_user_model()
IST = ZoneInfo("Asia/Kolkata")


def _setup_doctor(*, email="doc4@example.com", reg="REG-400", slot_length=30):
    u = User.objects.create_user(
        email=email, password="StrongPassword!123", full_name=f"Dr {email}", is_staff=True
    )
    dept, _ = __import__(
        "apps.directory.models", fromlist=["Department"]
    ).Department.objects.get_or_create(name="General Medicine", defaults={"description": "Gen Med"})
    doc = create_doctor_profile(
        user=u,
        department=dept,
        qualifications="MBBS, MD",
        registration_number=reg,
        consultation_fee=Decimal("500.00"),
        slot_length_minutes=slot_length,
    )
    return doc


def _setup_patient(*, email="pat4@example.com", verified=True, has_user=True):
    if has_user:
        u = User.objects.create_user(
            email=email, password="StrongPassword!123", full_name=f"Pat {email}"
        )
        if verified:
            u.mark_email_verified()
        return create_patient_profile(name=u.full_name, phone="9876543210", email=u.email, user=u)
    return create_patient_profile(name="Walkin Patient", phone="9000000001", email="")


def _setup_receptionist(email="rec4@example.com"):
    u = User.objects.create_user(
        email=email, password="StrongPassword!123", full_name="Receptionist", is_staff=True
    )
    g, _ = Group.objects.get_or_create(name=ROLE_RECEPTIONIST)
    u.groups.add(g)
    return u


class ConcurrencyBookingTests(TransactionTestCase):
    """Real PostgreSQL separate-connection concurrency tests."""

    def test_parallel_requests_same_doctor_slot_create_exactly_one_appointment(self):
        doc = _setup_doctor(email="conc_doc@example.com", reg="CONC-1")
        add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
        now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)
        slot_start = datetime(2026, 12, 14, 9, 30, tzinfo=IST)

        patients = [_setup_patient(email=f"conc_p{i}@example.com", verified=True) for i in range(6)]

        def _try_book(patient):
            connections.close_all()
            try:
                book_appointment(
                    patient=patient,
                    doctor=doc,
                    start_at=slot_start,
                    source=BookingSource.ONLINE,
                    booked_by=patient.user,
                    now=now,
                )
                return "SUCCESS"
            except SlotUnavailableError:
                return "TAKEN"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(_try_book, patients))

        assert results.count("SUCCESS") == 1
        assert results.count("TAKEN") == 5
        assert (
            Appointment.objects.filter(doctor=doc, start_at=slot_start.astimezone(UTC)).count() == 1
        )

    def test_parallel_requests_same_patient_cannot_overlap_or_exceed_upcoming_limit(self):
        doc1 = _setup_doctor(email="p_doc1@example.com", reg="PDOC-1")
        doc2 = _setup_doctor(email="p_doc2@example.com", reg="PDOC-2")
        doc3 = _setup_doctor(email="p_doc3@example.com", reg="PDOC-3")
        doc4 = _setup_doctor(email="p_doc4@example.com", reg="PDOC-4")

        for doc in (doc1, doc2, doc3, doc4):
            add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(13, 0))
            add_weekly_schedule(doctor=doc, weekday=1, start_time=time(9, 0), end_time=time(13, 0))

        patient = _setup_patient(email="busy_pat@example.com", verified=True)
        now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)

        # 1. Parallel booking for SAME patient at SAME time across 2 doctors -> only 1 succeeds
        same_time = datetime(2026, 12, 14, 10, 0, tzinfo=IST)

        def _book_same_time(doc):
            connections.close_all()
            try:
                book_appointment(
                    patient=patient,
                    doctor=doc,
                    start_at=same_time,
                    source=BookingSource.ONLINE,
                    booked_by=patient.user,
                    now=now,
                )
                return "OK"
            except SlotUnavailableError:
                return "CONFLICT"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            overlap_results = list(pool.map(_book_same_time, [doc1, doc2]))

        assert overlap_results.count("OK") == 1
        assert overlap_results.count("CONFLICT") == 1

        # 2. Parallel booking across 4 non-overlapping slots -> max 3 total upcoming enforced
        different_slots = [
            (doc3, datetime(2026, 12, 14, 11, 0, tzinfo=IST)),
            (doc4, datetime(2026, 12, 14, 12, 0, tzinfo=IST)),
            (doc1, datetime(2026, 12, 15, 9, 0, tzinfo=IST)),
            (doc2, datetime(2026, 12, 15, 10, 0, tzinfo=IST)),
        ]

        def _book_diff(pair):
            doc, st = pair
            connections.close_all()
            try:
                book_appointment(
                    patient=patient,
                    doctor=doc,
                    start_at=st,
                    source=BookingSource.ONLINE,
                    booked_by=patient.user,
                    now=now,
                )
                return "OK"
            except BookingRuleViolation:
                return "LIMIT"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            limit_results = list(pool.map(_book_diff, different_slots))

        assert limit_results.count("OK") == 2  # 1 existing + 2 new == 3 max upcoming
        assert limit_results.count("LIMIT") == 2
        assert Appointment.objects.filter(patient=patient).count() == 3


@pytest.mark.django_db
def test_direct_orm_overlap_check_and_half_open_constraints():
    doc1 = _setup_doctor(email="orm_d1@example.com", reg="ORM-1")
    doc2 = _setup_doctor(email="orm_d2@example.com", reg="ORM-2")
    p1 = _setup_patient(email="orm_p1@example.com")
    p2 = _setup_patient(email="orm_p2@example.com")

    t1 = datetime(2026, 12, 14, 9, 0, tzinfo=IST).astimezone(UTC)
    t2 = t1 + timedelta(minutes=30)
    t3 = t2 + timedelta(minutes=30)

    Appointment.objects.create(
        ref_code="HMS-ORM-0001",
        patient=p1,
        doctor=doc1,
        start_at=t1,
        end_at=t2,
        fee_snapshot=Decimal("500.00"),
    )

    # Doctor overlap rejected at DB level
    with pytest.raises(IntegrityError), transaction.atomic():
        Appointment.objects.create(
            ref_code="HMS-ORM-0002",
            patient=p2,
            doctor=doc1,
            start_at=t1 + timedelta(minutes=15),
            end_at=t2 + timedelta(minutes=15),
            fee_snapshot=Decimal("500.00"),
        )

    # Patient overlap (even with a different doctor) rejected at DB level
    with pytest.raises(IntegrityError), transaction.atomic():
        Appointment.objects.create(
            ref_code="HMS-ORM-0003",
            patient=p1,
            doctor=doc2,
            start_at=t1,
            end_at=t2,
            fee_snapshot=Decimal("500.00"),
        )

    # end_at <= start_at rejected at DB level
    with pytest.raises(IntegrityError), transaction.atomic():
        Appointment.objects.create(
            ref_code="HMS-ORM-0004",
            patient=p2,
            doctor=doc2,
            start_at=t2,
            end_at=t1,
            fee_snapshot=Decimal("500.00"),
        )

    # Back-to-back touching [t2, t3) succeeds!
    Appointment.objects.create(
        ref_code="HMS-ORM-0005",
        patient=p1,
        doctor=doc1,
        start_at=t2,
        end_at=t3,
        fee_snapshot=Decimal("500.00"),
    )

    # Cancelled appointment does NOT block the same slot
    Appointment.objects.create(
        ref_code="HMS-ORM-0006",
        patient=p2,
        doctor=doc2,
        start_at=t1,
        end_at=t2,
        status=AppointmentStatus.CANCELLED,
        fee_snapshot=Decimal("500.00"),
    )
    Appointment.objects.create(
        ref_code="HMS-ORM-0007",
        patient=p2,
        doctor=doc2,
        start_at=t1,
        end_at=t2,
        status=AppointmentStatus.SCHEDULED,
        fee_snapshot=Decimal("500.00"),
    )


@pytest.mark.django_db
def test_booking_rules_idempotency_and_staff_overrides():
    doc = _setup_doctor(email="rule_d@example.com", reg="RULE-1")
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(13, 0))
    now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)

    # Unverified email cannot book online
    unverified = _setup_patient(email="unver@example.com", verified=False)
    with pytest.raises(BookingRuleViolation, match="verify your email"):
        book_appointment(
            patient=unverified,
            doctor=doc,
            start_at=datetime(2026, 12, 14, 9, 0, tzinfo=IST),
            source=BookingSource.ONLINE,
            booked_by=unverified.user,
            now=now,
        )

    # Verified patient books with idempotency key (double submit returns same appointment)
    p = _setup_patient(email="ver@example.com", verified=True)
    slot1 = datetime(2026, 12, 14, 9, 0, tzinfo=IST)
    a1 = book_appointment(
        patient=p,
        doctor=doc,
        start_at=slot1,
        source=BookingSource.ONLINE,
        booked_by=p.user,
        idempotency_key="form-token-123",
        now=now,
    )
    a2 = book_appointment(
        patient=p,
        doctor=doc,
        start_at=slot1,
        source=BookingSource.ONLINE,
        booked_by=p.user,
        idempotency_key="form-token-123",
        now=now,
    )
    assert a1.id == a2.id
    assert (
        NotificationOutbox.objects.filter(
            appointment=a1, type=NotificationType.BOOKING_CONFIRMATION
        ).count()
        == 1
    )
    assert (
        NotificationOutbox.objects.filter(
            appointment=a1, type=NotificationType.REMINDER_24H
        ).count()
        == 1
    )

    # Second slot same doctor same day blocked for online patient
    slot2 = datetime(2026, 12, 14, 10, 0, tzinfo=IST)
    with pytest.raises(BookingRuleViolation, match="per doctor, per day"):
        book_appointment(
            patient=p,
            doctor=doc,
            start_at=slot2,
            source=BookingSource.ONLINE,
            booked_by=p.user,
            now=now,
        )

    # Staff override without reason fails; with reason succeeds and audits STAFF_OVERRIDE
    rec = _setup_receptionist()
    with pytest.raises(BookingRuleViolation, match="reason is mandatory"):
        book_appointment(
            patient=p,
            doctor=doc,
            start_at=slot2,
            source=BookingSource.PHONE,
            booked_by=rec,
            override_limits=True,
            override_reason="",
            now=now,
        )

    a3 = book_appointment(
        patient=p,
        doctor=doc,
        start_at=slot2,
        source=BookingSource.PHONE,
        booked_by=rec,
        override_limits=True,
        override_reason="Urgent follow-up requested by physician",
        now=now,
    )
    assert a3.ref_code.startswith("HMS-20261214-")
    assert AuditLog.objects.filter(action=AuditAction.STAFF_OVERRIDE, actor=rec).exists()


@pytest.mark.django_db
def test_walkin_booking_without_email_creates_no_outbox_rows():
    doc = _setup_doctor(email="walk_d@example.com", reg="WALK-1")
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
    walkin_pat = _setup_patient(has_user=False)
    rec = _setup_receptionist("walk_rec@example.com")

    # Currently in-progress slot [09:30, 10:00) at 09:45 IST
    now = datetime(2026, 12, 14, 9, 45, tzinfo=IST)
    appt = book_appointment(
        patient=walkin_pat,
        doctor=doc,
        start_at=datetime(2026, 12, 14, 9, 30, tzinfo=IST),
        source=BookingSource.WALK_IN,
        booked_by=rec,
        now=now,
    )
    assert appt.status == AppointmentStatus.SCHEDULED
    assert NotificationOutbox.objects.filter(appointment=appt).count() == 0


@pytest.mark.django_db
def test_reschedule_atomicity_and_cutoff_rules():
    doc = _setup_doctor(email="resch_d@example.com", reg="RESCH-1")
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
    p1 = _setup_patient(email="resch_p1@example.com")
    p2 = _setup_patient(email="resch_p2@example.com")

    now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)
    s1 = datetime(2026, 12, 14, 9, 0, tzinfo=IST)
    s2 = datetime(2026, 12, 14, 10, 0, tzinfo=IST)
    s3 = datetime(2026, 12, 14, 11, 0, tzinfo=IST)

    appt1 = book_appointment(
        patient=p1, doctor=doc, start_at=s1, source=BookingSource.ONLINE, booked_by=p1.user, now=now
    )
    book_appointment(
        patient=p2, doctor=doc, start_at=s2, source=BookingSource.ONLINE, booked_by=p2.user, now=now
    )

    # Failed reschedule onto busy slot s2 leaves appt1 completely unchanged
    with pytest.raises(SlotUnavailableError):
        reschedule_appointment(appointment=appt1, new_start_at=s2, actor=p1.user, now=now)
    appt1.refresh_from_db()
    assert appt1.start_at == s1.astimezone(UTC)

    # Inside 2h cut-off fails for patient
    near_now = datetime(2026, 12, 14, 7, 30, tzinfo=IST)  # 1.5h before 09:00
    with pytest.raises(BookingRuleViolation, match="within 2 hours"):
        reschedule_appointment(appointment=appt1, new_start_at=s3, actor=p1.user, now=near_now)
    appt1.refresh_from_db()
    assert appt1.start_at == s1.astimezone(UTC)

    # Valid reschedule moves slot, replaces 24h reminder, and appends event
    moved = reschedule_appointment(appointment=appt1, new_start_at=s3, actor=p1.user, now=now)
    assert moved.start_at == s3.astimezone(UTC)
    assert (
        NotificationOutbox.objects.filter(
            appointment=moved,
            type=NotificationType.REMINDER_24H,
            status=NotificationStatus.CANCELLED,
        ).count()
        == 1
    )
    assert (
        NotificationOutbox.objects.filter(
            appointment=moved, type=NotificationType.REMINDER_24H, status=NotificationStatus.PENDING
        ).count()
        == 1
    )
    assert (
        NotificationOutbox.objects.filter(
            appointment=moved, type=NotificationType.RESCHEDULE
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_complete_status_transition_matrix_and_visit_note_immutability():
    doc = _setup_doctor(email="wf_d@example.com", reg="WF-1")
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(13, 0))
    add_weekly_schedule(doctor=doc, weekday=1, start_time=time(9, 0), end_time=time(13, 0))
    p = _setup_patient(email="wf_p@example.com")
    rec = _setup_receptionist("wf_rec@example.com")

    book_now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)
    appt_time = datetime(2026, 12, 14, 9, 0, tzinfo=IST)
    appt = book_appointment(
        patient=p,
        doctor=doc,
        start_at=appt_time,
        source=BookingSource.ONLINE,
        booked_by=p.user,
        now=book_now,
    )

    # Disallowed from SCHEDULED: start, complete, check-in on wrong day, no-show before +15m
    with pytest.raises(InvalidStatusTransition):
        start_consultation(appointment=appt, actor=doc.user)
    with pytest.raises(InvalidStatusTransition):
        complete_consultation(appointment=appt, actor=doc.user)
    with pytest.raises(BookingRuleViolation, match="appointment date"):
        checkin_appointment(appointment=appt, actor=rec, now=book_now)
    with pytest.raises(BookingRuleViolation, match="15 minutes"):
        mark_noshow_appointment(appointment=appt, actor=rec, now=appt_time + timedelta(minutes=14))

    # Check-in allowed on appointment date
    checkin_now = datetime(2026, 12, 14, 8, 50, tzinfo=IST)
    appt = checkin_appointment(appointment=appt, actor=rec, now=checkin_now)
    assert appt.status == AppointmentStatus.CHECKED_IN

    # Disallowed from CHECKED_IN: check-in again, no-show, complete, reschedule
    with pytest.raises(InvalidStatusTransition):
        checkin_appointment(appointment=appt, actor=rec, now=checkin_now)
    with pytest.raises(InvalidStatusTransition):
        mark_noshow_appointment(appointment=appt, actor=rec, now=appt_time + timedelta(minutes=20))
    with pytest.raises(InvalidStatusTransition):
        complete_consultation(appointment=appt, actor=doc.user)
    with pytest.raises(InvalidStatusTransition):
        reschedule_appointment(
            appointment=appt, new_start_at=appt_time + timedelta(hours=1), actor=rec, now=book_now
        )

    # Start consultation (only assigned doctor)
    other_doc = _setup_doctor(email="other_d@example.com", reg="WF-2")
    with pytest.raises(InvalidStatusTransition):
        start_consultation(appointment=appt, actor=other_doc.user)
    appt = start_consultation(appointment=appt, actor=doc.user)
    assert appt.status == AppointmentStatus.IN_CONSULTATION

    # Disallowed from IN_CONSULTATION: cancel, no-show, check-in, complete without finalised note
    with pytest.raises(InvalidStatusTransition):
        cancel_appointment(appointment=appt, actor=rec, now=checkin_now)
    with pytest.raises(BookingRuleViolation, match="finalised"):
        complete_consultation(appointment=appt, actor=doc.user)

    # Draft note is NOT enough; must be finalised
    note = save_visit_note_draft(
        appointment=appt,
        doctor_user=doc.user,
        symptoms="Fever",
        diagnosis="Viral URI",
        clinical_notes="Rest",
    )
    add_prescription_item(
        visit_note=note,
        doctor_user=doc.user,
        medicine="Paracetamol 500mg",
        dose="1 tablet",
        frequency="TDS",
        duration="3 days",
    )
    with pytest.raises(BookingRuleViolation, match="finalised"):
        complete_consultation(appointment=appt, actor=doc.user)

    note = finalise_visit_note(visit_note=note, doctor_user=doc.user)
    # Finalised note cannot be edited or deleted
    with pytest.raises(ValidationError, match="Finalised visit notes"):
        save_visit_note_draft(appointment=appt, doctor_user=doc.user, symptoms="Changed")
    note.symptoms = "Tampered"
    with pytest.raises(ValidationError, match="immutable"):
        note.save()
    with pytest.raises(PermissionError):
        note.delete()

    amendment = add_note_amendment(
        visit_note=note, author=doc.user, text="Addendum note", reason="Clarification"
    )
    assert amendment.visit_note_id == note.id

    # Complete consultation now succeeds
    appt = complete_consultation(appointment=appt, actor=doc.user)
    assert appt.status == AppointmentStatus.COMPLETED

    # Terminal states cannot transition anywhere
    with pytest.raises(InvalidStatusTransition):
        cancel_appointment(appointment=appt, actor=rec, now=checkin_now)

    # NO_SHOW and CANCELLED paths
    appt_ns = book_appointment(
        patient=p,
        doctor=doc,
        start_at=datetime(2026, 12, 15, 9, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p.user,
        now=book_now,
    )
    appt_ns = mark_noshow_appointment(
        appointment=appt_ns, actor=rec, now=datetime(2026, 12, 15, 9, 15, tzinfo=IST)
    )
    assert appt_ns.status == AppointmentStatus.NO_SHOW
    with pytest.raises(InvalidStatusTransition):
        checkin_appointment(
            appointment=appt_ns, actor=rec, now=datetime(2026, 12, 15, 9, 20, tzinfo=IST)
        )

    p2_cancel = _setup_patient(email="wf_p2@example.com")
    appt_c = book_appointment(
        patient=p2_cancel,
        doctor=doc,
        start_at=datetime(2026, 12, 15, 10, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p2_cancel.user,
        now=book_now,
    )
    # Patient cannot cancel within 2h; staff can cancel with override reason
    with pytest.raises(BookingRuleViolation, match="within 2 hours"):
        cancel_appointment(
            appointment=appt_c,
            actor=p2_cancel.user,
            now=datetime(2026, 12, 15, 8, 30, tzinfo=IST),
        )
    appt_c = cancel_appointment(
        appointment=appt_c,
        actor=rec,
        override_cutoff=True,
        override_reason="Patient called emergency desk",
        now=datetime(2026, 12, 15, 8, 30, tzinfo=IST),
    )
    assert appt_c.status == AppointmentStatus.CANCELLED
    assert (
        NotificationOutbox.objects.filter(
            appointment=appt_c, type=NotificationType.CANCELLATION
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_leave_holiday_and_schedule_removal_flag_needs_reschedule():
    doc = _setup_doctor(email="impact_d@example.com", reg="IMP-1")
    s_mon = add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
    add_weekly_schedule(doctor=doc, weekday=1, start_time=time(9, 0), end_time=time(12, 0))
    add_weekly_schedule(doctor=doc, weekday=2, start_time=time(9, 0), end_time=time(12, 0))

    p = _setup_patient(email="imp_p@example.com")
    admin_user = User.objects.create_user(
        email="imp_admin@example.com",
        password="StrongPassword!123",
        full_name="Admin",
        is_staff=True,
    )
    now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)

    a_mon = book_appointment(
        patient=p,
        doctor=doc,
        start_at=datetime(2026, 12, 14, 9, 30, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p.user,
        now=now,
    )
    a_tue = book_appointment(
        patient=p,
        doctor=doc,
        start_at=datetime(2026, 12, 15, 9, 30, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p.user,
        now=now,
    )
    a_wed = book_appointment(
        patient=p,
        doctor=doc,
        start_at=datetime(2026, 12, 16, 9, 30, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p.user,
        now=now,
    )

    # 1. Approved leave flags Tuesday appointment without cancelling or moving it
    leave = create_schedule_exception(
        doctor=doc,
        start_dt=datetime(2026, 12, 15, 9, 0, tzinfo=IST),
        end_dt=datetime(2026, 12, 15, 11, 0, tzinfo=IST),
        exception_type=ExceptionType.LEAVE,
        reason="Personal emergency",
        actor=doc.user,
    )
    review_schedule_exception(exception=leave, approve=True, actor=admin_user)
    a_tue.refresh_from_db()
    assert a_tue.status == AppointmentStatus.SCHEDULED
    assert a_tue.needs_reschedule is True
    assert NotificationOutbox.objects.filter(
        appointment=a_tue, type=NotificationType.NEEDS_RESCHEDULE
    ).exists()

    # 2. Holiday blocks Wednesday and flags a_wed
    create_holiday(
        holiday_date=date(2026, 12, 16), name="Hospital Foundation Day", actor=admin_user
    )
    a_wed.refresh_from_db()
    assert a_wed.status == AppointmentStatus.SCHEDULED
    assert a_wed.needs_reschedule is True

    # 3. Removing Monday weekly schedule flags a_mon
    remove_weekly_schedule(schedule=s_mon, actor=admin_user)
    a_mon.refresh_from_db()
    assert a_mon.status == AppointmentStatus.SCHEDULED
    assert a_mon.needs_reschedule is True
    assert list_needs_reschedule_appointments().count() == 3


@pytest.mark.django_db
def test_appointment_events_immutable_and_admin_readonly_and_selectors():
    doc = _setup_doctor(email="sel_d@example.com", reg="SEL-1")
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(11, 0))
    p = _setup_patient(email="sel_p@example.com")
    now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)

    # Slots exclude booked appointment
    slots_before = get_available_slots_for_doctor_and_date(
        doctor=doc, target_date=date(2026, 12, 14), now=now
    )
    assert len(slots_before) == 4

    appt = book_appointment(
        patient=p,
        doctor=doc,
        start_at=datetime(2026, 12, 14, 9, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p.user,
        now=now,
    )
    slots_after = get_available_slots_for_doctor_and_date(
        doctor=doc, target_date=date(2026, 12, 14), now=now
    )
    assert len(slots_after) == 3

    assert list_appointments_for_patient(patient=p).count() == 1
    assert get_appointment_for_patient(appointment_id=appt.id, patient=p) == appt

    g_doc, _ = Group.objects.get_or_create(name=ROLE_DOCTOR)
    doc.user.groups.add(g_doc)
    assert get_appointment_for_staff(appointment_id=appt.id, actor=doc.user) == appt

    event = appt.events.first()
    event.reason = "Tamper"
    with pytest.raises(ValidationError, match="append-only"):
        event.save()
    with pytest.raises(PermissionError, match="append-only"):
        event.delete()
    with pytest.raises(PermissionError, match="append-only"):
        AppointmentEvent.objects.all().update(reason="Tamper")
    with pytest.raises(PermissionError, match="append-only"):
        AppointmentEvent.objects.all().delete()

    req = RequestFactory().get("/")
    req.user = doc.user
    for admin_cls, model_cls in (
        (AppointmentAdmin, Appointment),
        (AppointmentEventAdmin, AppointmentEvent),
        (VisitNoteAdmin, VisitNote),
    ):
        adm = admin_cls(model_cls, AdminSite())
        assert adm.has_add_permission(req) is False
        assert adm.has_change_permission(req) is False
        assert adm.has_delete_permission(req) is False

    # Scoped selector 404 checks
    other_p = _setup_patient(email="other_sel_p@example.com")
    with pytest.raises(Http404):
        get_appointment_for_patient(appointment_id=appt.id, patient=other_p)
    with pytest.raises(Http404):
        get_appointment_for_staff(appointment_id=appt.id, actor=other_p.user)
    rec = _setup_receptionist("sel_rec@example.com")
    assert get_appointment_for_staff(appointment_id=appt.id, actor=rec) == appt


@pytest.mark.django_db
def test_records_service_guards_and_patient_cancellation_before_cutoff():
    doc = _setup_doctor(email="recguard_d@example.com", reg="RG-1")
    other_doc = _setup_doctor(email="recguard_d2@example.com", reg="RG-2")
    add_weekly_schedule(doctor=doc, weekday=0, start_time=time(9, 0), end_time=time(12, 0))
    p = _setup_patient(email="recguard_p@example.com")
    now = datetime(2026, 12, 10, 9, 0, tzinfo=IST)
    appt = book_appointment(
        patient=p,
        doctor=doc,
        start_at=datetime(2026, 12, 14, 9, 0, tzinfo=IST),
        source=BookingSource.ONLINE,
        booked_by=p.user,
        now=now,
    )

    with pytest.raises(ValidationError, match="assigned doctor"):
        save_visit_note_draft(appointment=appt, doctor_user=other_doc.user, symptoms="X")

    note = save_visit_note_draft(appointment=appt, doctor_user=doc.user, symptoms="Cough")
    note = save_visit_note_draft(appointment=appt, doctor_user=doc.user, symptoms="Dry cough")
    with pytest.raises(ValidationError, match="Only finalised"):
        add_note_amendment(visit_note=note, author=doc.user, text="Add", reason="Fix")
    with pytest.raises(ValidationError, match="assigned doctor"):
        add_prescription_item(
            visit_note=note,
            doctor_user=other_doc.user,
            medicine="Med",
            dose="1",
            frequency="OD",
            duration="1d",
        )
    with pytest.raises(ValidationError, match="assigned doctor"):
        finalise_visit_note(visit_note=note, doctor_user=other_doc.user)

    note = finalise_visit_note(visit_note=note, doctor_user=doc.user)
    with pytest.raises(ValidationError, match="already finalised"):
        finalise_visit_note(visit_note=note, doctor_user=doc.user)
    with pytest.raises(ValidationError, match="finalised note"):
        add_prescription_item(
            visit_note=note,
            doctor_user=doc.user,
            medicine="Med",
            dose="1",
            frequency="OD",
            duration="1d",
        )
    with pytest.raises(ValidationError, match="assigned doctor"):
        add_note_amendment(visit_note=note, author=other_doc.user, text="X", reason="Y")

    # Patient cancels cleanly more than 2 hours before start
    cancelled = cancel_appointment(
        appointment=appt, actor=p.user, reason="Unable to attend", now=now
    )
    assert cancelled.status == AppointmentStatus.CANCELLED
