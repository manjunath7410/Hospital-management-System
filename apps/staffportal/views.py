"""Staff portal views (protected by Staff2FAAndTimeoutMiddleware + role decorators)."""

import csv
import io
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.decorators import role_required, staff_2fa_required
from apps.accounts.roles import ROLE_DOCTOR, ROLE_HOSPITAL_ADMIN, ROLE_RECEPTIONIST
from apps.accounts.selectors import get_staff_user_by_uuid, list_staff_users
from apps.accounts.services import (
    change_user_password,
    create_staff_user,
    update_staff_user_roles_and_status,
)
from apps.appointments.exceptions import BookingError
from apps.appointments.models import AppointmentStatus, BookingSource
from apps.appointments.selectors import (
    build_appointment_report_queryset,
    compute_appointment_report_metrics,
    get_admin_dashboard_summary,
    get_appointment_for_doctor,
    get_appointment_for_staff,
    get_available_slots_for_doctor_and_date,
    list_appointments_for_patient,
    list_doctor_appointments_for_date,
    list_needs_reschedule_appointments,
    list_reception_queue,
)
from apps.appointments.services import (
    book_appointment,
    cancel_appointment,
    checkin_appointment,
    complete_consultation,
    mark_noshow_appointment,
    record_report_export_audit,
    reschedule_appointment,
    start_consultation,
)
from apps.audit.models import AuditAction
from apps.audit.selectors import list_audit_logs
from apps.audit.services import log_audit_event
from apps.core.utils import get_client_ip, sanitize_csv_cell
from apps.directory.models import DoctorProfile
from apps.directory.selectors import (
    get_department_for_admin,
    get_doctor_for_admin,
    get_doctor_profile_for_user,
    list_all_departments,
    list_all_doctors,
)
from apps.directory.services import (
    create_department,
    create_doctor_profile,
    update_department,
    update_doctor_profile,
)
from apps.patients.selectors import get_patient_profile_for_staff, search_patients_for_staff
from apps.patients.services import (
    create_patient_profile,
    link_online_account_to_walkin_profile,
    update_patient_demographics,
)
from apps.portal.forms import StyledPasswordChangeForm, parse_target_date
from apps.records.models import VisitNote
from apps.records.selectors import list_visible_visit_notes_for_doctor
from apps.records.services import (
    add_note_amendment,
    add_prescription_item,
    finalise_visit_note,
    save_visit_note_draft,
)
from apps.scheduling.models import ExceptionType
from apps.scheduling.selectors import (
    get_exception_by_uuid,
    get_holiday_by_uuid,
    get_weekly_schedule_for_doctor,
    list_all_exceptions,
    list_exceptions_for_doctor,
    list_holidays,
    list_weekly_schedules_for_doctor,
)
from apps.scheduling.services import (
    add_weekly_schedule,
    create_holiday,
    create_schedule_exception,
    delete_holiday,
    remove_weekly_schedule,
    review_schedule_exception,
)
from apps.scheduling.slots import get_hospital_timezone

from .forms import (
    AdminExtraSessionForm,
    AppointmentReportFilterForm,
    AuditLogFilterForm,
    DepartmentForm,
    DoctorCreateForm,
    DoctorUpdateForm,
    HolidayForm,
    LeaveRequestForm,
    LinkOnlineAccountForm,
    NoteAmendmentForm,
    PrescriptionItemForm,
    StaffBookAppointmentForm,
    StaffCancelForm,
    StaffPatientForm,
    StaffRescheduleForm,
    StaffUserCreateForm,
    StaffUserUpdateForm,
    VisitNoteForm,
    WeeklyScheduleForm,
)


def _safe_redirect(request, default_url_name: str, **default_kwargs):
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if next_url and url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(next_url)
    return redirect(reverse(default_url_name, kwargs=default_kwargs))


@staff_2fa_required
def staff_home_view(request):
    roles = list(request.user.groups.values_list("name", flat=True))
    is_receptionist = ROLE_RECEPTIONIST in roles
    is_doctor = ROLE_DOCTOR in roles
    is_admin = ROLE_HOSPITAL_ADMIN in roles

    summary = get_admin_dashboard_summary() if (is_receptionist or is_admin) else None
    doctor_profile = None
    doctor_today_count = 0
    if is_doctor:
        doctor_profile = DoctorProfile.objects.filter(user=request.user).first()
        if doctor_profile is not None:
            doctor_today_count = list_doctor_appointments_for_date(doctor=doctor_profile).count()

    return render(
        request,
        "staffportal/home.html",
        {
            "roles": roles,
            "is_receptionist": is_receptionist,
            "is_doctor": is_doctor,
            "is_admin": is_admin,
            "summary": summary,
            "doctor_profile": doctor_profile,
            "doctor_today_count": doctor_today_count,
        },
    )


@staff_2fa_required
def staff_account_view(request):
    roles = list(request.user.groups.values_list("name", flat=True))
    return render(request, "staffportal/account.html", {"roles": roles})


@staff_2fa_required
def staff_change_password_view(request):
    form = StyledPasswordChangeForm(user=request.user, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        change_user_password(
            user=request.user,
            new_password=form.cleaned_data["new_password1"],
            request=request,
        )
        messages.success(request, "Your password has been updated.")
        return redirect("staffportal:account")
    return render(request, "staffportal/change_password.html", {"form": form})


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def staff_patient_detail_view(request, patient_id):
    patient = get_patient_profile_for_staff(patient_id=patient_id, actor=request.user)
    log_audit_event(
        action=AuditAction.PATIENT_RECORD_VIEWED,
        actor=request.user,
        object_type="PatientProfile",
        object_id=str(patient.id),
        ip_address=get_client_ip(request),
    )
    appts_qs = list_appointments_for_patient(patient=patient)
    page_obj = Paginator(appts_qs, 20).get_page(request.GET.get("page"))
    link_form = LinkOnlineAccountForm() if patient.user_id is None else None
    has_email = bool(patient.email or (patient.user_id and patient.user.email))
    return render(
        request,
        "staffportal/patient_detail.html",
        {
            "patient": patient,
            "page_obj": page_obj,
            "link_form": link_form,
            "has_email": has_email,
        },
    )


# ---------------------------------------------------------------------------
# Reception operations (Receptionist & Hospital Admin)
# ---------------------------------------------------------------------------


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_queue_view(request):
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    selected_date = parse_target_date(request.GET.get("date"), default_date=today_local)
    selected_doctor_id = (request.GET.get("doctor") or "").strip() or None
    selected_status = (request.GET.get("status") or "").strip()

    doctors = list(
        DoctorProfile.objects.select_related("user", "department")
        .filter(is_active=True)
        .order_by("user__full_name")
    )
    valid_doctor_ids = {str(d.id) for d in doctors}
    if selected_doctor_id not in valid_doctor_ids:
        selected_doctor_id = None
    valid_statuses = {code for code, _label in AppointmentStatus.choices}
    if selected_status not in valid_statuses:
        selected_status = ""

    queue_qs = list_reception_queue(
        target_date=selected_date,
        doctor_id=selected_doctor_id,
        status=selected_status,
    )
    page_obj = Paginator(queue_qs, 20).get_page(request.GET.get("page"))
    query_prefix = urlencode(
        {
            "date": selected_date.isoformat(),
            "doctor": selected_doctor_id or "",
            "status": selected_status,
        }
    )
    return render(
        request,
        "staffportal/reception_queue.html",
        {
            "page_obj": page_obj,
            "query_prefix": query_prefix,
            "selected_date": selected_date,
            "selected_doctor_id": selected_doctor_id or "",
            "selected_status": selected_status,
            "doctors": doctors,
            "status_choices": AppointmentStatus.choices,
        },
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_needs_reschedule_view(request):
    qs = list_needs_reschedule_appointments()
    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(
        request,
        "staffportal/reception_needs_reschedule.html",
        {"page_obj": page_obj},
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_patient_search_view(request):
    query = (request.GET.get("q") or "").strip()
    qs = search_patients_for_staff(query=query, actor=request.user)
    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))
    query_prefix = urlencode({"q": query}) if query else ""
    return render(
        request,
        "staffportal/reception_patients.html",
        {"page_obj": page_obj, "query": query, "query_prefix": query_prefix},
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_patient_register_view(request):
    form = StaffPatientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        profile = create_patient_profile(
            name=form.cleaned_data["name"],
            phone=form.cleaned_data["phone"],
            email=form.cleaned_data["email"],
            date_of_birth=form.cleaned_data["date_of_birth"],
            sex=form.cleaned_data["sex"],
            blood_group=form.cleaned_data["blood_group"],
            allergies=form.cleaned_data["allergies"],
            emergency_contact=form.cleaned_data["emergency_contact"],
            address=form.cleaned_data["address"],
            actor=request.user,
            ip_address=get_client_ip(request),
        )
        messages.success(request, f"Patient registered with MRN {profile.mrn}.")
        if not profile.email:
            messages.info(
                request,
                "No email address recorded — automated email reminders will not be sent.",
            )
        return redirect("staffportal:patient_detail", patient_id=profile.id)
    return render(
        request,
        "staffportal/reception_patient_form.html",
        {"form": form, "is_edit": False},
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_patient_edit_view(request, patient_id):
    patient = get_patient_profile_for_staff(patient_id=patient_id, actor=request.user)
    form = StaffPatientForm(
        request.POST or None,
        initial={
            "name": patient.name,
            "date_of_birth": patient.date_of_birth,
            "sex": patient.sex,
            "phone": patient.phone,
            "email": patient.email,
            "blood_group": patient.blood_group,
            "allergies": patient.allergies,
            "emergency_contact": patient.emergency_contact,
            "address": patient.address,
        },
    )
    if request.method == "POST" and form.is_valid():
        update_patient_demographics(
            profile=patient,
            actor=request.user,
            name=form.cleaned_data["name"],
            phone=form.cleaned_data["phone"],
            email=form.cleaned_data["email"],
            date_of_birth=form.cleaned_data["date_of_birth"],
            sex=form.cleaned_data["sex"],
            blood_group=form.cleaned_data["blood_group"],
            allergies=form.cleaned_data["allergies"],
            emergency_contact=form.cleaned_data["emergency_contact"],
            address=form.cleaned_data["address"],
            ip_address=get_client_ip(request),
        )
        messages.success(request, "Patient demographics updated.")
        return redirect("staffportal:patient_detail", patient_id=patient.id)
    return render(
        request,
        "staffportal/reception_patient_form.html",
        {"form": form, "patient": patient, "is_edit": True},
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
@require_POST
def reception_patient_link_view(request, patient_id):
    patient = get_patient_profile_for_staff(patient_id=patient_id, actor=request.user)
    form = LinkOnlineAccountForm(request.POST)
    if form.is_valid():
        try:
            link_online_account_to_walkin_profile(
                walkin_profile=patient,
                online_user=form.cleaned_data["online_user"],
                actor=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Online account linked to this walk-in record.")
        except ValidationError as exc:
            messages.error(request, exc.message if hasattr(exc, "message") else str(exc))
    else:
        messages.error(request, "Please select a valid verified online account to link.")
    return redirect("staffportal:patient_detail", patient_id=patient.id)


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_book_view(request, patient_id):
    patient = get_patient_profile_for_staff(patient_id=patient_id, actor=request.user)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()

    doctors = list(
        DoctorProfile.objects.select_related("user", "department")
        .filter(is_active=True, department__is_active=True)
        .order_by("user__full_name")
    )
    requested_doctor_id = request.POST.get("doctor") or request.GET.get("doctor")
    selected_doctor = next((d for d in doctors if str(d.id) == str(requested_doctor_id)), None)
    if selected_doctor is None and doctors:
        selected_doctor = doctors[0]

    selected_date = parse_target_date(
        request.POST.get("date") or request.GET.get("date"),
        default_date=today_local,
    )

    if request.method == "POST":
        form = StaffBookAppointmentForm(request.POST)
        if form.is_valid():
            selected_doctor = form.cleaned_data["doctor"]
            selected_date = form.cleaned_data["date"]
            try:
                appt = book_appointment(
                    patient=patient,
                    doctor=selected_doctor,
                    start_at=form.cleaned_data["slot_start"],
                    source=form.cleaned_data["source"],
                    reason=form.cleaned_data["reason"],
                    booked_by=request.user,
                    override_limits=form.cleaned_data["override_limits"],
                    override_reason=form.cleaned_data["override_reason"],
                    ip_address=get_client_ip(request),
                )
                messages.success(request, f"Appointment booked. Reference: {appt.ref_code}")
                if not patient.email and not (patient.user_id and patient.user.email):
                    messages.info(
                        request,
                        "This patient has no email address on file — no email confirmation or "
                        "reminder will be sent.",
                    )
                return redirect("staffportal:patient_detail", patient_id=patient.id)
            except (BookingError, ValidationError) as exc:
                form.add_error(None, str(exc))
    else:
        form = StaffBookAppointmentForm(
            initial={
                "doctor": selected_doctor.id if selected_doctor else None,
                "date": selected_date,
                "source": BookingSource.WALK_IN,
            }
        )

    slots = (
        get_available_slots_for_doctor_and_date(
            doctor=selected_doctor,
            target_date=selected_date,
            mode="staff_walkin",
            require_online_booking=False,
        )
        if selected_doctor
        else []
    )
    has_email = bool(patient.email or (patient.user_id and patient.user.email))
    return render(
        request,
        "staffportal/reception_book.html",
        {
            "patient": patient,
            "form": form,
            "doctors": doctors,
            "selected_doctor": selected_doctor,
            "selected_date": selected_date,
            "slots": slots,
            "has_email": has_email,
        },
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
@require_GET
def reception_book_slots_htmx_view(request, patient_id):
    get_patient_profile_for_staff(patient_id=patient_id, actor=request.user)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    selected_date = parse_target_date(request.GET.get("date"), default_date=today_local)
    doctor_id = request.GET.get("doctor")
    doctor = (
        DoctorProfile.objects.filter(id=doctor_id, is_active=True, department__is_active=True)
        .select_related("user", "department")
        .first()
        if doctor_id
        else None
    )
    slots = (
        get_available_slots_for_doctor_and_date(
            doctor=doctor,
            target_date=selected_date,
            mode="staff_walkin",
            require_online_booking=False,
        )
        if doctor
        else []
    )
    return render(
        request,
        "staffportal/includes/_staff_slot_picker.html",
        {"slots": slots, "selected_date": selected_date, "doctor": doctor},
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
@require_POST
def reception_checkin_view(request, appointment_id):
    appt = get_appointment_for_staff(appointment_id=appointment_id, actor=request.user)
    try:
        checkin_appointment(appointment=appt, actor=request.user)
        messages.success(request, f"Checked in {appt.ref_code}.")
    except BookingError as exc:
        messages.error(request, str(exc))
    return _safe_redirect(request, "staffportal:reception_queue")


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
@require_POST
def reception_noshow_view(request, appointment_id):
    appt = get_appointment_for_staff(appointment_id=appointment_id, actor=request.user)
    try:
        mark_noshow_appointment(appointment=appt, actor=request.user)
        messages.info(request, f"Marked {appt.ref_code} as No-Show.")
    except BookingError as exc:
        messages.error(request, str(exc))
    return _safe_redirect(request, "staffportal:reception_queue")


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_reschedule_view(request, appointment_id):
    appt = get_appointment_for_staff(appointment_id=appointment_id, actor=request.user)
    tz = get_hospital_timezone()
    default_date = max(
        appt.start_at.astimezone(tz).date(),
        timezone.now().astimezone(tz).date(),
    )
    selected_date = parse_target_date(
        request.POST.get("date") or request.GET.get("date"),
        default_date=default_date,
    )

    if request.method == "POST":
        form = StaffRescheduleForm(request.POST)
        if form.is_valid():
            try:
                updated = reschedule_appointment(
                    appointment=appt,
                    new_start_at=form.cleaned_data["slot_start"],
                    actor=request.user,
                    override_cutoff=form.cleaned_data["override_cutoff"],
                    override_reason=form.cleaned_data["override_reason"],
                    ip_address=get_client_ip(request),
                )
                messages.success(
                    request,
                    f"Appointment {updated.ref_code} rescheduled successfully.",
                )
                return redirect("staffportal:reception_queue")
            except (BookingError, ValidationError) as exc:
                form.add_error(None, str(exc))
    else:
        form = StaffRescheduleForm(initial={"date": selected_date})

    slots = get_available_slots_for_doctor_and_date(
        doctor=appt.doctor,
        target_date=selected_date,
        mode="staff_walkin",
        require_online_booking=False,
        exclude_appointment_id=appt.id,
    )
    return render(
        request,
        "staffportal/reception_reschedule.html",
        {
            "appointment": appt,
            "form": form,
            "slots": slots,
            "selected_date": selected_date,
            "max_date": timezone.now().astimezone(tz).date()
            + timedelta(days=int(getattr(settings, "BOOKING_MAX_DAYS_AHEAD", 60))),
        },
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
@require_GET
def reception_reschedule_slots_htmx_view(request, appointment_id):
    appt = get_appointment_for_staff(appointment_id=appointment_id, actor=request.user)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    selected_date = parse_target_date(request.GET.get("date"), default_date=today_local)
    slots = get_available_slots_for_doctor_and_date(
        doctor=appt.doctor,
        target_date=selected_date,
        mode="staff_walkin",
        require_online_booking=False,
        exclude_appointment_id=appt.id,
    )
    return render(
        request,
        "staffportal/includes/_staff_slot_picker.html",
        {"slots": slots, "selected_date": selected_date, "doctor": appt.doctor},
    )


@staff_2fa_required
@role_required(ROLE_RECEPTIONIST, ROLE_HOSPITAL_ADMIN)
def reception_cancel_view(request, appointment_id):
    appt = get_appointment_for_staff(appointment_id=appointment_id, actor=request.user)
    form = StaffCancelForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            cancel_appointment(
                appointment=appt,
                actor=request.user,
                reason=form.cleaned_data["reason"],
                override_cutoff=form.cleaned_data["override_cutoff"],
                override_reason=form.cleaned_data["override_reason"],
                ip_address=get_client_ip(request),
            )
            messages.info(request, f"Appointment {appt.ref_code} cancelled.")
            return _safe_redirect(request, "staffportal:reception_queue")
        except BookingError as exc:
            form.add_error(None, str(exc))
    return render(
        request,
        "staffportal/reception_cancel.html",
        {"appointment": appt, "form": form},
    )


# ---------------------------------------------------------------------------
# Doctor consultations, visit notes & prescriptions
# ---------------------------------------------------------------------------


@staff_2fa_required
@role_required(ROLE_DOCTOR)
def doctor_today_view(request):
    doctor = get_doctor_profile_for_user(user=request.user)
    tz = get_hospital_timezone()
    today_local = timezone.now().astimezone(tz).date()
    selected_date = parse_target_date(request.GET.get("date"), default_date=today_local)
    appts_qs = list_doctor_appointments_for_date(doctor=doctor, target_date=selected_date)
    page_obj = Paginator(appts_qs, 20).get_page(request.GET.get("page"))
    return render(
        request,
        "staffportal/doctor_today.html",
        {
            "doctor": doctor,
            "page_obj": page_obj,
            "selected_date": selected_date,
            "query_prefix": urlencode({"date": selected_date.isoformat()}),
        },
    )


@staff_2fa_required
@role_required(ROLE_DOCTOR)
def doctor_consultation_view(request, appointment_id):
    doctor = get_doctor_profile_for_user(user=request.user)
    appt = get_appointment_for_doctor(appointment_id=appointment_id, doctor=doctor)
    visit_note = (
        VisitNote.objects.filter(appointment=appt)
        .prefetch_related("prescription_items", "amendments", "amendments__author")
        .first()
    )
    prior_notes = list(
        list_visible_visit_notes_for_doctor(patient=appt.patient, doctor=doctor).exclude(
            appointment=appt
        )
    )
    log_audit_event(
        action=AuditAction.PATIENT_RECORD_VIEWED,
        actor=request.user,
        object_type="PatientProfile",
        object_id=str(appt.patient_id),
        ip_address=get_client_ip(request),
        metadata={"via": "doctor_consultation"},
    )
    if visit_note is not None or prior_notes:
        log_audit_event(
            action=AuditAction.VISIT_NOTE_VIEWED,
            actor=request.user,
            object_type="VisitNote",
            object_id=str(visit_note.id) if visit_note else str(prior_notes[0].id),
            ip_address=get_client_ip(request),
            metadata={"via": "doctor_consultation", "prior_notes_count": len(prior_notes)},
        )

    note_initial = {}
    if visit_note is not None:
        note_initial = {
            "symptoms": visit_note.symptoms,
            "diagnosis": visit_note.diagnosis,
            "clinical_notes": visit_note.clinical_notes,
            "advice": visit_note.advice,
            "follow_up_date": visit_note.follow_up_date,
        }

    is_active_visit = appt.status in (
        AppointmentStatus.CHECKED_IN,
        AppointmentStatus.IN_CONSULTATION,
    )
    can_edit_note = is_active_visit and not (visit_note and visit_note.is_finalised)
    return render(
        request,
        "staffportal/doctor_consultation.html",
        {
            "doctor": doctor,
            "appointment": appt,
            "patient": appt.patient,
            "visit_note": visit_note,
            "prior_notes": prior_notes,
            "note_form": VisitNoteForm(initial=note_initial),
            "prescription_form": PrescriptionItemForm(),
            "amendment_form": NoteAmendmentForm(),
            "can_edit_note": can_edit_note,
            "can_start": appt.status == AppointmentStatus.CHECKED_IN,
            "can_complete": appt.status == AppointmentStatus.IN_CONSULTATION
            and bool(visit_note and visit_note.is_finalised),
        },
    )


@staff_2fa_required
@role_required(ROLE_DOCTOR)
@require_POST
def doctor_start_consultation_view(request, appointment_id):
    doctor = get_doctor_profile_for_user(user=request.user)
    appt = get_appointment_for_doctor(appointment_id=appointment_id, doctor=doctor)
    try:
        start_consultation(appointment=appt, actor=request.user)
        messages.success(request, "Consultation started.")
    except BookingError as exc:
        messages.error(request, str(exc))
    return redirect("staffportal:doctor_consultation", appointment_id=appt.id)


@staff_2fa_required
@role_required(ROLE_DOCTOR)
@require_POST
def doctor_complete_consultation_view(request, appointment_id):
    doctor = get_doctor_profile_for_user(user=request.user)
    appt = get_appointment_for_doctor(appointment_id=appointment_id, doctor=doctor)
    try:
        complete_consultation(appointment=appt, actor=request.user)
        messages.success(request, "Consultation marked completed.")
    except BookingError as exc:
        messages.error(request, str(exc))
    return redirect("staffportal:doctor_consultation", appointment_id=appt.id)


@staff_2fa_required
@role_required(ROLE_DOCTOR)
@require_POST
def doctor_save_note_view(request, appointment_id):
    doctor = get_doctor_profile_for_user(user=request.user)
    appt = get_appointment_for_doctor(appointment_id=appointment_id, doctor=doctor)
    if appt.status not in (AppointmentStatus.CHECKED_IN, AppointmentStatus.IN_CONSULTATION):
        messages.error(request, "Visit notes can only be edited for checked-in or active visits.")
        return redirect("staffportal:doctor_consultation", appointment_id=appt.id)

    form = VisitNoteForm(request.POST)
    if form.is_valid():
        try:
            save_visit_note_draft(
                appointment=appt,
                doctor_user=request.user,
                symptoms=form.cleaned_data["symptoms"],
                diagnosis=form.cleaned_data["diagnosis"],
                clinical_notes=form.cleaned_data["clinical_notes"],
                advice=form.cleaned_data["advice"],
                follow_up_date=form.cleaned_data["follow_up_date"],
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Visit note draft saved.")
        except ValidationError as exc:
            messages.error(request, exc.message if hasattr(exc, "message") else str(exc))
    else:
        messages.error(request, "Please check the visit note fields.")
    return redirect("staffportal:doctor_consultation", appointment_id=appt.id)


@staff_2fa_required
@role_required(ROLE_DOCTOR)
@require_POST
def doctor_add_prescription_view(request, appointment_id):
    doctor = get_doctor_profile_for_user(user=request.user)
    appt = get_appointment_for_doctor(appointment_id=appointment_id, doctor=doctor)
    if appt.status not in (AppointmentStatus.CHECKED_IN, AppointmentStatus.IN_CONSULTATION):
        messages.error(
            request, "Prescriptions can only be added during checked-in or active visits."
        )
        return redirect("staffportal:doctor_consultation", appointment_id=appt.id)

    form = PrescriptionItemForm(request.POST)
    if form.is_valid():
        try:
            visit_note = VisitNote.objects.filter(appointment=appt).first()
            if visit_note is None:
                visit_note = save_visit_note_draft(
                    appointment=appt,
                    doctor_user=request.user,
                    ip_address=get_client_ip(request),
                )
            add_prescription_item(
                visit_note=visit_note,
                doctor_user=request.user,
                medicine=form.cleaned_data["medicine"],
                dose=form.cleaned_data["dose"],
                frequency=form.cleaned_data["frequency"],
                duration=form.cleaned_data["duration"],
                instructions=form.cleaned_data["instructions"],
            )
            messages.success(request, "Prescription item added.")
        except ValidationError as exc:
            messages.error(request, exc.message if hasattr(exc, "message") else str(exc))
    else:
        messages.error(request, "Please fill all required prescription item fields.")
    return redirect("staffportal:doctor_consultation", appointment_id=appt.id)


@staff_2fa_required
@role_required(ROLE_DOCTOR)
@require_POST
def doctor_finalise_note_view(request, appointment_id):
    doctor = get_doctor_profile_for_user(user=request.user)
    appt = get_appointment_for_doctor(appointment_id=appointment_id, doctor=doctor)
    visit_note = VisitNote.objects.filter(appointment=appt).first()
    if visit_note is None:
        messages.error(request, "Save a visit note draft before finalising.")
        return redirect("staffportal:doctor_consultation", appointment_id=appt.id)
    try:
        finalise_visit_note(
            visit_note=visit_note,
            doctor_user=request.user,
            ip_address=get_client_ip(request),
        )
        messages.success(request, "Visit note finalised and locked.")
    except ValidationError as exc:
        messages.error(request, exc.message if hasattr(exc, "message") else str(exc))
    return redirect("staffportal:doctor_consultation", appointment_id=appt.id)


@staff_2fa_required
@role_required(ROLE_DOCTOR)
@require_POST
def doctor_amend_note_view(request, appointment_id):
    doctor = get_doctor_profile_for_user(user=request.user)
    appt = get_appointment_for_doctor(appointment_id=appointment_id, doctor=doctor)
    visit_note = VisitNote.objects.filter(appointment=appt).first()
    if visit_note is None:
        messages.error(request, "No finalised visit note exists to amend.")
        return redirect("staffportal:doctor_consultation", appointment_id=appt.id)

    form = NoteAmendmentForm(request.POST)
    if form.is_valid():
        try:
            add_note_amendment(
                visit_note=visit_note,
                author=request.user,
                text=form.cleaned_data["text"],
                reason=form.cleaned_data["reason"],
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Amendment recorded.")
        except ValidationError as exc:
            messages.error(request, exc.message if hasattr(exc, "message") else str(exc))
    else:
        messages.error(request, "Both amendment text and reason are required.")
    return redirect("staffportal:doctor_consultation", appointment_id=appt.id)


# ---------------------------------------------------------------------------
# Doctor own schedule & leave requests
# ---------------------------------------------------------------------------


@staff_2fa_required
@role_required(ROLE_DOCTOR)
def doctor_own_schedule_view(request):
    doctor = get_doctor_profile_for_user(user=request.user)
    schedules = list_weekly_schedules_for_doctor(doctor=doctor)
    exceptions = list_exceptions_for_doctor(doctor=doctor)
    return render(
        request,
        "staffportal/doctor_schedule.html",
        {"doctor": doctor, "schedules": schedules, "exceptions": exceptions},
    )


@staff_2fa_required
@role_required(ROLE_DOCTOR)
def doctor_leave_request_view(request):
    doctor = get_doctor_profile_for_user(user=request.user)
    form = LeaveRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            create_schedule_exception(
                doctor=doctor,
                start_dt=form.cleaned_data["start_dt"],
                end_dt=form.cleaned_data["end_dt"],
                exception_type=ExceptionType.LEAVE,
                reason=form.cleaned_data["reason"],
                actor=request.user,
                auto_approve=False,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Leave request submitted for admin approval.")
            return redirect("staffportal:doctor_schedule")
        except ValidationError as exc:
            form.add_error(None, exc)

    return render(request, "staffportal/doctor_leave.html", {"doctor": doctor, "form": form})


# ---------------------------------------------------------------------------
# Hospital Admin: Departments, Doctors, Schedules, Leave, Holidays
# ---------------------------------------------------------------------------


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_departments_view(request):
    form = DepartmentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        create_department(
            name=form.cleaned_data["name"],
            description=form.cleaned_data["description"],
            is_active=form.cleaned_data["is_active"],
            actor=request.user,
            ip_address=get_client_ip(request),
        )
        messages.success(request, "Department created.")
        return redirect("staffportal:admin_departments")

    paginator = Paginator(list_all_departments(), 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "staffportal/admin_departments.html",
        {"form": form, "page_obj": page_obj},
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_department_edit_view(request, department_id):
    dept = get_department_for_admin(department_id=department_id)
    if request.method == "POST":
        form = DepartmentForm(request.POST)
        if form.is_valid():
            update_department(
                department=dept,
                name=form.cleaned_data["name"],
                description=form.cleaned_data["description"],
                is_active=form.cleaned_data["is_active"],
                actor=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Department updated.")
            return redirect("staffportal:admin_departments")
    else:
        form = DepartmentForm(
            initial={
                "name": dept.name,
                "description": dept.description,
                "is_active": dept.is_active,
            }
        )
    return render(
        request,
        "staffportal/admin_department_edit.html",
        {"form": form, "department": dept},
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_doctors_view(request):
    form = DoctorCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        create_doctor_profile(
            user=form.cleaned_data["user"],
            department=form.cleaned_data["department"],
            qualifications=form.cleaned_data["qualifications"],
            registration_number=form.cleaned_data["registration_number"],
            consultation_fee=form.cleaned_data["consultation_fee"],
            slot_length_minutes=form.cleaned_data["slot_length_minutes"],
            bio=form.cleaned_data["bio"],
            accepts_online_booking=form.cleaned_data["accepts_online_booking"],
            is_active=form.cleaned_data["is_active"],
            actor=request.user,
            ip_address=get_client_ip(request),
        )
        messages.success(request, "Doctor profile created.")
        return redirect("staffportal:admin_doctors")

    paginator = Paginator(list_all_doctors(), 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "staffportal/admin_doctors.html",
        {"form": form, "page_obj": page_obj},
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_doctor_edit_view(request, doctor_id):
    doctor = get_doctor_for_admin(doctor_id=doctor_id)
    if request.method == "POST":
        form = DoctorUpdateForm(request.POST)
        if form.is_valid():
            update_doctor_profile(
                doctor=doctor,
                department=form.cleaned_data["department"],
                qualifications=form.cleaned_data["qualifications"],
                registration_number=form.cleaned_data["registration_number"],
                consultation_fee=form.cleaned_data["consultation_fee"],
                slot_length_minutes=form.cleaned_data["slot_length_minutes"],
                bio=form.cleaned_data["bio"],
                accepts_online_booking=form.cleaned_data["accepts_online_booking"],
                is_active=form.cleaned_data["is_active"],
                actor=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Doctor profile updated.")
            return redirect("staffportal:admin_doctors")
    else:
        form = DoctorUpdateForm(
            initial={
                "department": doctor.department,
                "qualifications": doctor.qualifications,
                "registration_number": doctor.registration_number,
                "consultation_fee": doctor.consultation_fee,
                "slot_length_minutes": doctor.slot_length_minutes,
                "bio": doctor.bio,
                "accepts_online_booking": doctor.accepts_online_booking,
                "is_active": doctor.is_active,
            }
        )
    return render(
        request,
        "staffportal/admin_doctor_edit.html",
        {"form": form, "doctor": doctor},
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_doctor_schedule_view(request, doctor_id):
    doctor = get_doctor_for_admin(doctor_id=doctor_id)
    weekly_form = WeeklyScheduleForm(request.POST if "add_weekly" in request.POST else None)
    exception_form = AdminExtraSessionForm(
        request.POST if "add_exception" in request.POST else None
    )

    if request.method == "POST" and "add_weekly" in request.POST and weekly_form.is_valid():
        try:
            add_weekly_schedule(
                doctor=doctor,
                weekday=weekly_form.cleaned_data["weekday"],
                start_time=weekly_form.cleaned_data["start_time"],
                end_time=weekly_form.cleaned_data["end_time"],
                actor=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Weekly session added.")
            return redirect("staffportal:admin_doctor_schedule", doctor_id=doctor.id)
        except ValidationError as exc:
            weekly_form.add_error(None, exc)

    if request.method == "POST" and "add_exception" in request.POST and exception_form.is_valid():
        try:
            create_schedule_exception(
                doctor=doctor,
                start_dt=exception_form.cleaned_data["start_dt"],
                end_dt=exception_form.cleaned_data["end_dt"],
                exception_type=exception_form.cleaned_data["exception_type"],
                reason=exception_form.cleaned_data["reason"],
                actor=request.user,
                auto_approve=True,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Schedule exception saved and approved.")
            return redirect("staffportal:admin_doctor_schedule", doctor_id=doctor.id)
        except ValidationError as exc:
            exception_form.add_error(None, exc)

    return render(
        request,
        "staffportal/admin_doctor_schedule.html",
        {
            "doctor": doctor,
            "weekly_form": weekly_form,
            "exception_form": exception_form,
            "schedules": list_weekly_schedules_for_doctor(doctor=doctor),
            "exceptions": list_exceptions_for_doctor(doctor=doctor),
        },
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
@require_POST
def admin_schedule_remove_view(request, doctor_id, schedule_id):
    doctor = get_doctor_for_admin(doctor_id=doctor_id)
    schedule = get_weekly_schedule_for_doctor(schedule_id=schedule_id, doctor=doctor)
    remove_weekly_schedule(schedule=schedule, actor=request.user, ip_address=get_client_ip(request))
    messages.info(request, "Weekly session removed.")
    return redirect("staffportal:admin_doctor_schedule", doctor_id=doctor.id)


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_leave_list_view(request):
    status_filter = request.GET.get("status", "").strip()
    paginator = Paginator(list_all_exceptions(status=status_filter), 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "staffportal/admin_leave_list.html",
        {"page_obj": page_obj, "status_filter": status_filter},
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
@require_POST
def admin_leave_review_view(request, exception_id, approve: bool):
    exc = get_exception_by_uuid(exception_id=exception_id)
    try:
        review_schedule_exception(
            exception=exc,
            approve=approve,
            actor=request.user,
            ip_address=get_client_ip(request),
        )
        messages.success(
            request,
            "Schedule request approved." if approve else "Schedule request rejected.",
        )
    except ValidationError as err:
        messages.error(request, str(err))
    return redirect("staffportal:admin_leave_list")


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_holidays_view(request):
    form = HolidayForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            create_holiday(
                holiday_date=form.cleaned_data["date"],
                name=form.cleaned_data["name"],
                actor=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Holiday added.")
            return redirect("staffportal:admin_holidays")
        except ValidationError as exc:
            form.add_error(None, exc)

    paginator = Paginator(list_holidays(), 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "staffportal/admin_holidays.html",
        {"form": form, "page_obj": page_obj},
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
@require_POST
def admin_holiday_delete_view(request, holiday_id):
    holiday = get_holiday_by_uuid(holiday_id=holiday_id)
    delete_holiday(holiday=holiday, actor=request.user, ip_address=get_client_ip(request))
    messages.info(request, "Holiday deleted.")
    return redirect("staffportal:admin_holidays")


# ---------------------------------------------------------------------------
# Hospital Admin dashboard & staff/role management
# ---------------------------------------------------------------------------


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_dashboard_view(request):
    summary = get_admin_dashboard_summary()
    return render(request, "staffportal/admin_dashboard.html", {"summary": summary})


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_staff_list_view(request):
    form = StaffUserCreateForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            create_staff_user(
                email=form.cleaned_data["email"],
                full_name=form.cleaned_data["full_name"],
                phone=form.cleaned_data["phone"],
                password=form.cleaned_data["password1"],
                role_names=form.cleaned_data["roles"],
                actor=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Staff account created.")
            return redirect("staffportal:admin_staff_list")
        except (ValueError, ValidationError) as exc:
            form.add_error(None, str(exc))

    page_obj = Paginator(list_staff_users(), 20).get_page(request.GET.get("page"))
    return render(
        request,
        "staffportal/admin_staff_list.html",
        {"form": form, "page_obj": page_obj},
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_staff_edit_view(request, user_id):
    target_user = get_staff_user_by_uuid(user_id=user_id)
    current_roles = list(target_user.groups.values_list("name", flat=True))
    form = StaffUserUpdateForm(
        request.POST or None,
        initial={"roles": current_roles, "is_active": target_user.is_active},
    )
    if request.method == "POST" and form.is_valid():
        try:
            update_staff_user_roles_and_status(
                target_user=target_user,
                role_names=form.cleaned_data["roles"],
                is_active=form.cleaned_data["is_active"],
                actor=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, "Staff user roles and status updated.")
            return redirect("staffportal:admin_staff_list")
        except (ValueError, ValidationError) as exc:
            form.add_error(None, str(exc))

    return render(
        request,
        "staffportal/admin_staff_edit.html",
        {"target_user": target_user, "form": form},
    )


# ---------------------------------------------------------------------------
# Hospital Admin reports, CSV export & audit log viewer
# ---------------------------------------------------------------------------


def _extract_report_filters(form: AppointmentReportFilterForm) -> dict:
    if not form.is_valid():
        return {
            "start_date": None,
            "end_date": None,
            "doctor_id": None,
            "department_id": None,
            "status": "",
            "source": "",
        }
    cd = form.cleaned_data
    return {
        "start_date": cd.get("start_date"),
        "end_date": cd.get("end_date"),
        "doctor_id": cd["doctor"].id if cd.get("doctor") else None,
        "department_id": cd["department"].id if cd.get("department") else None,
        "status": cd.get("status") or "",
        "source": cd.get("source") or "",
    }


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_reports_view(request):
    form = AppointmentReportFilterForm(request.GET or None)
    filters = _extract_report_filters(form)
    qs = build_appointment_report_queryset(**filters)
    metrics = compute_appointment_report_metrics(qs)
    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))

    query_params = {k: v for k, v in request.GET.items() if k != "page" and v}
    return render(
        request,
        "staffportal/admin_reports.html",
        {
            "form": form,
            "metrics": metrics,
            "page_obj": page_obj,
            "query_prefix": urlencode(query_params),
        },
    )


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
@require_POST
def admin_reports_export_view(request):
    form = AppointmentReportFilterForm(request.POST)
    filters = _extract_report_filters(form)
    rows = list(build_appointment_report_queryset(**filters))
    tz = get_hospital_timezone()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Reference Code",
            "Date (Hospital Time)",
            "Start Time",
            "End Time",
            "Department",
            "Doctor",
            "Patient MRN",
            "Patient Name",
            "Source",
            "Status",
            "Needs Reschedule",
        ]
    )
    for appt in rows:
        local_start = appt.start_at.astimezone(tz)
        local_end = appt.end_at.astimezone(tz)
        writer.writerow(
            [
                sanitize_csv_cell(appt.ref_code),
                local_start.strftime("%Y-%m-%d"),
                local_start.strftime("%H:%M"),
                local_end.strftime("%H:%M"),
                sanitize_csv_cell(appt.doctor.department.name),
                sanitize_csv_cell(appt.doctor.user.full_name),
                sanitize_csv_cell(appt.patient.mrn),
                sanitize_csv_cell(appt.patient.name),
                sanitize_csv_cell(appt.get_source_display()),
                sanitize_csv_cell(appt.get_status_display()),
                "Yes" if appt.needs_reschedule else "No",
            ]
        )

    record_report_export_audit(
        actor=request.user,
        row_count=len(rows),
        filters={
            "start_date": filters["start_date"].isoformat() if filters["start_date"] else "",
            "end_date": filters["end_date"].isoformat() if filters["end_date"] else "",
            "doctor_id": str(filters["doctor_id"]) if filters["doctor_id"] else "",
            "department_id": str(filters["department_id"]) if filters["department_id"] else "",
            "status": filters["status"],
            "source": filters["source"],
        },
        ip_address=get_client_ip(request),
    )

    response = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="appointments-report.csv"'
    return response


@staff_2fa_required
@role_required(ROLE_HOSPITAL_ADMIN)
def admin_audit_logs_view(request):
    form = AuditLogFilterForm(request.GET or None)
    if form.is_valid():
        cd = form.cleaned_data
        qs = list_audit_logs(
            action=cd.get("action") or "",
            object_type=cd.get("object_type") or "",
            actor_query=cd.get("actor") or "",
            start_date=cd.get("start_date"),
            end_date=cd.get("end_date"),
        )
    else:
        qs = list_audit_logs()

    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))
    query_params = {k: v for k, v in request.GET.items() if k != "page" and v}
    return render(
        request,
        "staffportal/admin_audit_logs.html",
        {
            "form": form,
            "page_obj": page_obj,
            "query_prefix": urlencode(query_params),
        },
    )
