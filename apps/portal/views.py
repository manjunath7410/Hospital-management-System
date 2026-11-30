"""Patient portal views (thin: authenticate, authorise, validate, call service, render)."""

import uuid
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.decorators import patient_required
from apps.accounts.services import change_user_password
from apps.appointments.exceptions import BookingError
from apps.appointments.models import AppointmentStatus, BookingSource
from apps.appointments.selectors import (
    get_appointment_for_patient,
    get_available_slots_for_doctor_and_date,
    list_appointments_for_patient,
)
from apps.appointments.services import (
    book_appointment,
    cancel_appointment,
    reschedule_appointment,
)
from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.ratelimit import rate_limit
from apps.core.utils import get_client_ip
from apps.directory.selectors import (
    get_public_doctor_by_uuid,
    list_active_departments,
    list_public_doctors,
)
from apps.patients.selectors import get_patient_profile_for_user
from apps.patients.services import update_own_patient_contact
from apps.records.selectors import get_finalised_visit_note_for_patient
from apps.scheduling.selectors import list_weekly_schedules_for_doctor
from apps.scheduling.slots import generate_slots_for_date, get_hospital_timezone

from .forms import (
    BookingConfirmForm,
    CancelAppointmentForm,
    PatientContactForm,
    RescheduleSlotForm,
    SlotSelectionForm,
    StyledPasswordChangeForm,
    parse_target_date,
)


def home_view(request):
    departments = list_active_departments()[:6]
    return render(request, "portal/home.html", {"departments": departments})


def department_list_view(request):
    paginator = Paginator(list_active_departments(), 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(request, "portal/department_list.html", {"page_obj": page_obj})


def doctor_list_view(request):
    query = request.GET.get("q", "").strip()
    department_id = request.GET.get("department", "").strip() or None
    online_only = request.GET.get("online_only") == "1"

    doctors = list_public_doctors(
        query=query,
        department_id=department_id,
        online_only=online_only,
    )
    paginator = Paginator(doctors, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "portal/doctor_list.html",
        {
            "page_obj": page_obj,
            "departments": list_active_departments(),
            "query": query,
            "selected_department": department_id or "",
            "online_only": online_only,
        },
    )


def doctor_detail_view(request, doctor_id):
    doctor = get_public_doctor_by_uuid(doctor_id=doctor_id)
    weekly_schedules = list_weekly_schedules_for_doctor(doctor=doctor)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    upcoming_days = []
    for offset in range(3):
        d = today_local + timedelta(days=offset)
        slots = generate_slots_for_date(doctor=doctor, target_date=d, mode="online")
        upcoming_days.append({"date": d, "slots": slots[:6], "total": len(slots)})
    return render(
        request,
        "portal/doctor_detail.html",
        {
            "doctor": doctor,
            "weekly_schedules": weekly_schedules,
            "upcoming_days": upcoming_days,
        },
    )


@patient_required
def dashboard_view(request):
    profile = get_patient_profile_for_user(user=request.user)
    upcoming = list_appointments_for_patient(patient=profile, status_scope="upcoming")[:5]
    return render(
        request,
        "portal/dashboard.html",
        {"profile": profile, "upcoming_appointments": upcoming},
    )


@patient_required
def book_select_view(request, doctor_id):
    profile = get_patient_profile_for_user(user=request.user)
    doctor = get_public_doctor_by_uuid(doctor_id=doctor_id)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    max_date = today_local + timedelta(days=int(getattr(settings, "BOOKING_MAX_DAYS_AHEAD", 60)))

    selected_date = parse_target_date(
        request.POST.get("date") or request.GET.get("date"),
        default_date=today_local,
    )
    slots = get_available_slots_for_doctor_and_date(
        doctor=doctor,
        target_date=selected_date,
        mode="online",
    )

    if request.method == "POST":
        form = SlotSelectionForm(request.POST)
        if form.is_valid():
            slot_start = form.cleaned_data["slot_start"]
            reason = form.cleaned_data["reason"]
            confirm_form = BookingConfirmForm(
                initial={
                    "slot_start": slot_start.isoformat(),
                    "reason": reason,
                    "idempotency_key": uuid.uuid4().hex,
                }
            )
            return render(
                request,
                "portal/book_confirm.html",
                {
                    "doctor": doctor,
                    "profile": profile,
                    "slot_start": slot_start,
                    "slot_end": slot_start + timedelta(minutes=doctor.slot_length_minutes),
                    "reason": reason,
                    "confirm_form": confirm_form,
                },
            )
    else:
        form = SlotSelectionForm(initial={"date": selected_date})

    return render(
        request,
        "portal/book_select.html",
        {
            "doctor": doctor,
            "profile": profile,
            "form": form,
            "slots": slots,
            "selected_date": selected_date,
            "min_date": today_local,
            "max_date": max_date,
            "slots_url": "portal:book_slots",
        },
    )


@patient_required
@require_GET
def book_slots_htmx_view(request, doctor_id):
    doctor = get_public_doctor_by_uuid(doctor_id=doctor_id)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    selected_date = parse_target_date(request.GET.get("date"), default_date=today_local)
    slots = get_available_slots_for_doctor_and_date(
        doctor=doctor,
        target_date=selected_date,
        mode="online",
    )
    return render(
        request,
        "portal/includes/_slot_picker.html",
        {"slots": slots, "selected_date": selected_date, "doctor": doctor},
    )


@patient_required
@rate_limit(
    scope="booking",
    limit_setting="RATELIMIT_BOOKING_LIMIT",
    window_setting="RATELIMIT_BOOKING_WINDOW",
    methods=("POST",),
)
def book_confirm_view(request, doctor_id):
    if request.method != "POST":
        return redirect("portal:book_select", doctor_id=doctor_id)

    profile = get_patient_profile_for_user(user=request.user)
    doctor = get_public_doctor_by_uuid(doctor_id=doctor_id)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    max_date = today_local + timedelta(days=int(getattr(settings, "BOOKING_MAX_DAYS_AHEAD", 60)))

    form = BookingConfirmForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Invalid booking submission. Please select a slot again.")
        return redirect("portal:book_select", doctor_id=doctor.id)

    slot_start = form.cleaned_data["slot_start"]
    selected_date = slot_start.astimezone(tz).date()

    try:
        appt = book_appointment(
            patient=profile,
            doctor=doctor,
            start_at=slot_start,
            source=BookingSource.ONLINE,
            reason=form.cleaned_data["reason"],
            booked_by=request.user,
            idempotency_key=form.cleaned_data["idempotency_key"],
            ip_address=get_client_ip(request),
        )
        messages.success(request, f"Appointment confirmed. Reference code: {appt.ref_code}")
        return redirect("portal:appointment_detail", appointment_id=appt.id)
    except BookingError as exc:
        messages.error(request, str(exc))
        slots = get_available_slots_for_doctor_and_date(
            doctor=doctor,
            target_date=selected_date,
            mode="online",
        )
        select_form = SlotSelectionForm(
            initial={"date": selected_date, "reason": form.cleaned_data["reason"]}
        )
        return render(
            request,
            "portal/book_select.html",
            {
                "doctor": doctor,
                "profile": profile,
                "form": select_form,
                "slots": slots,
                "selected_date": selected_date,
                "min_date": today_local,
                "max_date": max_date,
            },
        )


@patient_required
def appointment_list_view(request):
    profile = get_patient_profile_for_user(user=request.user)
    scope = request.GET.get("scope", "all").strip()
    if scope not in ("all", "upcoming", "past"):
        scope = "all"
    qs = list_appointments_for_patient(patient=profile, status_scope=scope)
    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "portal/appointment_list.html",
        {"page_obj": page_obj, "scope": scope},
    )


@patient_required
def appointment_detail_view(request, appointment_id):
    profile = get_patient_profile_for_user(user=request.user)
    appt = get_appointment_for_patient(appointment_id=appointment_id, patient=profile)
    note = getattr(appt, "visit_note", None)
    has_finalised_note = bool(note and note.is_finalised)
    return render(
        request,
        "portal/appointment_detail.html",
        {
            "appointment": appt,
            "has_finalised_note": has_finalised_note,
            "cancel_form": CancelAppointmentForm(),
            "can_modify": appt.status == AppointmentStatus.SCHEDULED,
            "can_cancel": appt.status
            in (AppointmentStatus.SCHEDULED, AppointmentStatus.CHECKED_IN),
        },
    )


@patient_required
def reschedule_view(request, appointment_id):
    profile = get_patient_profile_for_user(user=request.user)
    appt = get_appointment_for_patient(appointment_id=appointment_id, patient=profile)
    if appt.status != AppointmentStatus.SCHEDULED:
        messages.error(request, "Only scheduled appointments can be rescheduled.")
        return redirect("portal:appointment_detail", appointment_id=appt.id)

    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    max_date = today_local + timedelta(days=int(getattr(settings, "BOOKING_MAX_DAYS_AHEAD", 60)))
    default_date = max(today_local, appt.start_at.astimezone(tz).date())
    selected_date = parse_target_date(
        request.POST.get("date") or request.GET.get("date"),
        default_date=default_date,
    )

    if request.method == "POST":
        form = RescheduleSlotForm(request.POST)
        if form.is_valid():
            try:
                reschedule_appointment(
                    appointment=appt,
                    new_start_at=form.cleaned_data["slot_start"],
                    actor=request.user,
                    ip_address=get_client_ip(request),
                )
                messages.success(request, "Appointment rescheduled successfully.")
                return redirect("portal:appointment_detail", appointment_id=appt.id)
            except BookingError as exc:
                form.add_error(None, str(exc))
                selected_date = form.cleaned_data["slot_start"].astimezone(tz).date()
    else:
        form = RescheduleSlotForm(initial={"date": selected_date})

    slots = get_available_slots_for_doctor_and_date(
        doctor=appt.doctor,
        target_date=selected_date,
        mode="online",
        exclude_appointment_id=appt.id,
    )
    return render(
        request,
        "portal/reschedule.html",
        {
            "appointment": appt,
            "form": form,
            "slots": slots,
            "selected_date": selected_date,
            "min_date": today_local,
            "max_date": max_date,
        },
    )


@patient_required
@require_GET
def reschedule_slots_htmx_view(request, appointment_id):
    profile = get_patient_profile_for_user(user=request.user)
    appt = get_appointment_for_patient(appointment_id=appointment_id, patient=profile)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    selected_date = parse_target_date(request.GET.get("date"), default_date=today_local)
    slots = get_available_slots_for_doctor_and_date(
        doctor=appt.doctor,
        target_date=selected_date,
        mode="online",
        exclude_appointment_id=appt.id,
    )
    return render(
        request,
        "portal/includes/_slot_picker.html",
        {"slots": slots, "selected_date": selected_date, "doctor": appt.doctor},
    )


@patient_required
@require_POST
def cancel_view(request, appointment_id):
    profile = get_patient_profile_for_user(user=request.user)
    appt = get_appointment_for_patient(appointment_id=appointment_id, patient=profile)
    form = CancelAppointmentForm(request.POST)
    reason = form.cleaned_data["reason"] if form.is_valid() else ""
    try:
        cancel_appointment(
            appointment=appt,
            actor=request.user,
            reason=reason,
            ip_address=get_client_ip(request),
        )
        messages.info(request, "Your appointment has been cancelled.")
    except BookingError as exc:
        messages.error(request, str(exc))
    return redirect("portal:appointment_detail", appointment_id=appt.id)


@patient_required
@require_GET
def visit_note_view(request, appointment_id):
    profile = get_patient_profile_for_user(user=request.user)
    note = get_finalised_visit_note_for_patient(appointment_id=appointment_id, patient=profile)
    log_audit_event(
        action=AuditAction.VISIT_NOTE_VIEWED,
        actor=request.user,
        object_type="VisitNote",
        object_id=str(note.id),
        ip_address=get_client_ip(request),
    )
    return render(
        request, "portal/visit_note.html", {"note": note, "appointment": note.appointment}
    )


@patient_required
@require_GET
def prescription_print_view(request, appointment_id):
    profile = get_patient_profile_for_user(user=request.user)
    note = get_finalised_visit_note_for_patient(appointment_id=appointment_id, patient=profile)
    log_audit_event(
        action=AuditAction.VISIT_NOTE_VIEWED,
        actor=request.user,
        object_type="VisitNote",
        object_id=str(note.id),
        ip_address=get_client_ip(request),
        metadata={"printable_prescription": True},
    )
    return render(
        request,
        "portal/prescription_print.html",
        {"note": note, "appointment": note.appointment},
    )


@patient_required
def profile_view(request):
    profile = get_patient_profile_for_user(user=request.user)
    if request.method == "POST":
        form = PatientContactForm(request.POST)
        if form.is_valid():
            update_own_patient_contact(
                profile=profile,
                actor=request.user,
                phone=form.cleaned_data["phone"],
                address=form.cleaned_data["address"],
                emergency_contact=form.cleaned_data["emergency_contact"],
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Contact details updated.")
            return redirect("portal:profile")
    else:
        form = PatientContactForm(
            initial={
                "phone": profile.phone,
                "address": profile.address,
                "emergency_contact": profile.emergency_contact,
            }
        )
    return render(request, "portal/profile.html", {"profile": profile, "form": form})


@patient_required
def change_password_view(request):
    form = StyledPasswordChangeForm(user=request.user, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        change_user_password(
            user=request.user,
            new_password=form.cleaned_data["new_password1"],
            request=request,
        )
        messages.success(request, "Your password has been updated.")
        return redirect("portal:profile")
    return render(request, "portal/change_password.html", {"form": form})
