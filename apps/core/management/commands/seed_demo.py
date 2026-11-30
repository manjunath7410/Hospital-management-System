"""Development-only management command to populate fictional demo data."""

import base64
import os
import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.accounts.roles import (
    ROLE_DOCTOR,
    ROLE_HOSPITAL_ADMIN,
    ROLE_PATIENT,
    ROLE_RECEPTIONIST,
    ensure_groups_exist,
)
from apps.accounts.services import create_staff_user
from apps.appointments.models import Appointment, BookingSource
from apps.appointments.services import (
    book_appointment,
    checkin_appointment,
    complete_consultation,
    mark_noshow_appointment,
    start_consultation,
)
from apps.directory.models import Department, DoctorProfile
from apps.directory.services import create_department, create_doctor_profile
from apps.patients.models import BloodGroup, PatientProfile, Sex
from apps.patients.services import create_patient_profile
from apps.records.services import add_prescription_item, finalise_visit_note, save_visit_note_draft
from apps.scheduling.models import ExceptionType, Holiday, ScheduleException, Weekday
from apps.scheduling.services import add_weekly_schedule, create_holiday, create_schedule_exception
from apps.scheduling.slots import get_hospital_timezone

User = get_user_model()


def _next_clinic_day(start_date, *, min_offset: int, skip_dates: set | None = None):
    skip = skip_dates or set()
    candidate = start_date + timedelta(days=min_offset)
    while candidate.weekday() == Weekday.SUNDAY or candidate in skip:
        candidate += timedelta(days=1)
    return candidate


class Command(BaseCommand):
    help = "Seed fictional demo clinical, schedule, patient, and appointment data (dev only)."

    def handle(self, *args, **options):
        settings_mod = os.environ.get("DJANGO_SETTINGS_MODULE", "")
        if not settings.DEBUG or "prod" in settings_mod.lower():
            raise CommandError("seed_demo refuses to run in production or when DEBUG=False.")

        ensure_groups_exist()

        env_pw = (os.environ.get("HMS_DEMO_PASSWORD") or "").strip()
        generated_pw = False
        if env_pw:
            demo_password = env_pw
        else:
            demo_password = secrets.token_urlsafe(14) + "!1A"
            generated_pw = True

        with transaction.atomic():
            # Keep role groups ready even on clean DB
            patient_group = Group.objects.get(name=ROLE_PATIENT)

        admin_user, admin_created, admin_secret = self._get_or_create_staff(
            email="admin@demo.hms.local",
            full_name="Ananya Deshmukh",
            phone="+919800100001",
            password=demo_password,
            roles=[ROLE_HOSPITAL_ADMIN],
            actor=None,
        )
        recep_user, recep_created, recep_secret = self._get_or_create_staff(
            email="reception@demo.hms.local",
            full_name="Rohan Kulkarni",
            phone="+919800100002",
            password=demo_password,
            roles=[ROLE_RECEPTIONIST],
            actor=admin_user,
        )
        dr_asha_user, asha_created, asha_secret = self._get_or_create_staff(
            email="dr.asha@demo.hms.local",
            full_name="Asha Nair",
            phone="+919800100003",
            password=demo_password,
            roles=[ROLE_DOCTOR],
            actor=admin_user,
        )
        dr_vikram_user, vikram_created, vikram_secret = self._get_or_create_staff(
            email="dr.vikram@demo.hms.local",
            full_name="Vikram Sethi",
            phone="+919800100004",
            password=demo_password,
            roles=[ROLE_DOCTOR],
            actor=admin_user,
        )

        # Departments
        cardiology = self._get_or_create_dept(
            "Cardiology", "Cardiac outpatient consultations and ECG reviews.", admin_user
        )
        general_med = self._get_or_create_dept(
            "General Medicine", "Primary adult outpatient consultations.", admin_user
        )
        self._get_or_create_dept(
            "Pediatrics", "Child health and routine pediatric checkups.", admin_user
        )

        # Doctors & Mon-Sat weekly schedules
        dr_asha = self._get_or_create_doctor(
            user=dr_asha_user,
            department=cardiology,
            qualifications="MBBS, MD, DM (Cardiology)",
            registration_number="DEMO-MCI-1001",
            fee=Decimal("800.00"),
            slot_minutes=15,
            bio="Senior consultant cardiologist (fictional demo clinician).",
            actor=admin_user,
        )
        dr_vikram = self._get_or_create_doctor(
            user=dr_vikram_user,
            department=general_med,
            qualifications="MBBS, MD (General Medicine)",
            registration_number="DEMO-MCI-1002",
            fee=Decimal("500.00"),
            slot_minutes=15,
            bio="Outpatient general physician (fictional demo clinician).",
            actor=admin_user,
        )
        for doc in (dr_asha, dr_vikram):
            if not doc.weekly_schedules.exists():
                for day in (
                    Weekday.MONDAY,
                    Weekday.TUESDAY,
                    Weekday.WEDNESDAY,
                    Weekday.THURSDAY,
                    Weekday.FRIDAY,
                    Weekday.SATURDAY,
                ):
                    add_weekly_schedule(
                        doctor=doc,
                        weekday=day,
                        start_time=time(9, 0),
                        end_time=time(12, 30),
                        actor=admin_user,
                    )
                    add_weekly_schedule(
                        doctor=doc,
                        weekday=day,
                        start_time=time(14, 0),
                        end_time=time(17, 0),
                        actor=admin_user,
                    )

        tz = get_hospital_timezone()
        today_local = timezone.now().astimezone(tz).date()

        # Holiday (day + 15)
        holiday_date = today_local + timedelta(days=15)
        if not Holiday.objects.filter(date=holiday_date).exists():
            create_holiday(
                holiday_date=holiday_date, name="Hospital Founders Day", actor=admin_user
            )

        # Pending leave request for Dr. Vikram
        leave_day = _next_clinic_day(today_local, min_offset=8, skip_dates={holiday_date})
        if not ScheduleException.objects.filter(doctor=dr_vikram).exists():
            create_schedule_exception(
                doctor=dr_vikram,
                start_dt=datetime.combine(leave_day, time(9, 0), tzinfo=tz),
                end_dt=datetime.combine(leave_day, time(12, 30), tzinfo=tz),
                exception_type=ExceptionType.LEAVE,
                reason="Medical conference attendance (demo request)",
                actor=dr_vikram_user,
            )

        # Fictional patients (verified online users + walk-in without email)
        meera_user, meera_created = self._get_or_create_patient_user(
            email="meera.iyer@demo.example.com",
            full_name="Meera Iyer",
            phone="+919811100001",
            password=demo_password,
            patient_group=patient_group,
        )
        meera_profile = self._get_or_create_patient_profile(
            name="Meera Iyer",
            phone="+919811100001",
            email="meera.iyer@demo.example.com",
            user=meera_user,
            date_of_birth=datetime(1992, 5, 14).date(),
            sex=Sex.FEMALE,
            blood_group=BloodGroup.O_POS,
            allergies="Penicillin",
            actor=recep_user,
        )

        arjun_user, arjun_created = self._get_or_create_patient_user(
            email="arjun.kapoor@demo.example.com",
            full_name="Arjun Kapoor",
            phone="+919811100002",
            password=demo_password,
            patient_group=patient_group,
        )
        arjun_profile = self._get_or_create_patient_profile(
            name="Arjun Kapoor",
            phone="+919811100002",
            email="arjun.kapoor@demo.example.com",
            user=arjun_user,
            date_of_birth=datetime(1987, 11, 2).date(),
            sex=Sex.MALE,
            blood_group=BloodGroup.A_POS,
            allergies="",
            actor=recep_user,
        )

        walkin_rohan = self._get_or_create_patient_profile(
            name="Rohan Das",
            phone="+919811100003",
            email="",
            user=None,
            date_of_birth=datetime(1979, 8, 20).date(),
            sex=Sex.MALE,
            blood_group=BloodGroup.B_POS,
            allergies="Sulfa drugs",
            actor=recep_user,
        )

        # Sample appointments (idempotent per patient)
        day_plus_2 = _next_clinic_day(today_local, min_offset=2, skip_dates={holiday_date})
        day_plus_3 = _next_clinic_day(today_local, min_offset=3, skip_dates={holiday_date})
        completed_day = _next_clinic_day(today_local, min_offset=1, skip_dates={holiday_date})

        if not Appointment.objects.filter(patient=meera_profile).exists():
            # 1) Upcoming online booking
            book_appointment(
                patient=meera_profile,
                doctor=dr_asha,
                start_at=datetime.combine(day_plus_2, time(10, 0), tzinfo=tz),
                source=BookingSource.ONLINE,
                reason="Routine annual cardiac checkup (demo)",
                booked_by=meera_user,
                now=datetime.combine(today_local, time(8, 0), tzinfo=tz),
            )
            # 2) Completed historical/simulated visit with finalised note & Rx
            completed_start = datetime.combine(completed_day, time(9, 0), tzinfo=tz)
            completed_appt = book_appointment(
                patient=meera_profile,
                doctor=dr_vikram,
                start_at=completed_start,
                source=BookingSource.WALK_IN,
                reason="Seasonal viral fever follow-up (demo)",
                booked_by=recep_user,
                now=completed_start - timedelta(minutes=30),
            )
            checkin_appointment(appointment=completed_appt, actor=recep_user, now=completed_start)
            start_consultation(appointment=completed_appt, actor=dr_vikram_user)
            note = save_visit_note_draft(
                appointment=completed_appt,
                doctor_user=dr_vikram_user,
                symptoms="Mild fever and fatigue over 2 days (demo data)",
                diagnosis="Acute viral upper respiratory infection (demo)",
                clinical_notes="Vitals stable; throat mildly congested.",
                advice="Rest and oral hydration.",
            )
            add_prescription_item(
                visit_note=note,
                doctor_user=dr_vikram_user,
                medicine="Paracetamol 500mg",
                dose="1 tablet",
                frequency="SOS (max 3/day)",
                duration="3 days",
                instructions="Take after food if temperature > 100F",
            )
            finalise_visit_note(visit_note=note, doctor_user=dr_vikram_user)
            complete_consultation(appointment=completed_appt, actor=dr_vikram_user)

        if not Appointment.objects.filter(patient=walkin_rohan).exists():
            book_appointment(
                patient=walkin_rohan,
                doctor=dr_asha,
                start_at=datetime.combine(day_plus_3, time(9, 30), tzinfo=tz),
                source=BookingSource.WALK_IN,
                reason="Blood pressure evaluation (demo)",
                booked_by=recep_user,
                now=datetime.combine(today_local, time(8, 0), tzinfo=tz),
            )

        if not Appointment.objects.filter(patient=arjun_profile).exists():
            ns_start = datetime.combine(day_plus_3, time(10, 30), tzinfo=tz)
            ns_appt = book_appointment(
                patient=arjun_profile,
                doctor=dr_vikram,
                start_at=ns_start,
                source=BookingSource.PHONE,
                reason="General checkup (demo)",
                booked_by=recep_user,
                now=ns_start - timedelta(hours=3),
            )
            mark_noshow_appointment(
                appointment=ns_appt,
                actor=recep_user,
                now=ns_start + timedelta(minutes=20),
            )

        self.stdout.write(self.style.SUCCESS("Fictional demo data seeded cleanly."))
        created_any_user = any(
            [
                admin_created,
                recep_created,
                asha_created,
                vikram_created,
                meera_created,
                arjun_created,
            ]
        )
        if created_any_user:
            if generated_pw:
                self.stdout.write(
                    self.style.WARNING(
                        f"Generated one-time demo password for newly created users: {demo_password}"
                    )
                )
            else:
                self.stdout.write("Used HMS_DEMO_PASSWORD from environment for new demo users.")
        self.stdout.write("Demo accounts (all fictional):")
        for label, email, secret in (
            ("Hospital Admin", "admin@demo.hms.local", admin_secret),
            ("Receptionist", "reception@demo.hms.local", recep_secret),
            ("Doctor (Cardiology)", "dr.asha@demo.hms.local", asha_secret),
            ("Doctor (General Med)", "dr.vikram@demo.hms.local", vikram_secret),
            ("Patient (with email)", "meera.iyer@demo.example.com", None),
            ("Patient (with email)", "arjun.kapoor@demo.example.com", None),
        ):
            extra = f" | TOTP secret (shown on first create): {secret}" if secret else ""
            self.stdout.write(f"  - {label}: {email}{extra}")

    def _get_or_create_staff(self, *, email, full_name, phone, password, roles, actor):
        existing = User.objects.filter(email__iexact=email).first()
        if existing is not None:
            return existing, False, None
        user = create_staff_user(
            email=email,
            full_name=full_name,
            phone=phone,
            password=password,
            role_names=roles,
            actor=actor,
        )
        device = TOTPDevice.objects.create(user=user, name="demo", confirmed=True)
        secret_b32 = base64.b32encode(device.bin_key).decode("ascii").rstrip("=")
        return user, True, secret_b32

    def _get_or_create_dept(self, name, description, actor):
        existing = Department.objects.filter(name__iexact=name).first()
        if existing is not None:
            return existing
        return create_department(name=name, description=description, actor=actor)

    def _get_or_create_doctor(
        self,
        *,
        user,
        department,
        qualifications,
        registration_number,
        fee,
        slot_minutes,
        bio,
        actor,
    ):
        existing = DoctorProfile.objects.filter(registration_number=registration_number).first()
        if existing is not None:
            return existing
        return create_doctor_profile(
            user=user,
            department=department,
            qualifications=qualifications,
            registration_number=registration_number,
            consultation_fee=fee,
            slot_length_minutes=slot_minutes,
            bio=bio,
            actor=actor,
        )

    def _get_or_create_patient_user(self, *, email, full_name, phone, password, patient_group):
        existing = User.objects.filter(email__iexact=email).first()
        if existing is not None:
            return existing, False
        user = User.objects.create_user(
            email=email,
            password=password,
            full_name=full_name,
            phone=phone,
            email_verified_at=timezone.now(),
        )
        user.groups.add(patient_group)
        return user, True

    def _get_or_create_patient_profile(
        self, *, name, phone, email, user, date_of_birth, sex, blood_group, allergies, actor
    ):
        if user is not None:
            existing = PatientProfile.objects.filter(user=user).first()
            if existing is not None:
                return existing
        else:
            existing = PatientProfile.objects.filter(
                user__isnull=True, name=name, phone=phone
            ).first()
            if existing is not None:
                return existing
        return create_patient_profile(
            name=name,
            phone=phone,
            email=email,
            user=user,
            date_of_birth=date_of_birth,
            sex=sex,
            blood_group=blood_group,
            allergies=allergies,
            actor=actor,
        )
