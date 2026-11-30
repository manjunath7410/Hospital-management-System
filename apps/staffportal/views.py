"""Staff portal views (protected by Staff2FAAndTimeoutMiddleware + role decorators)."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.decorators import role_required, staff_2fa_required
from apps.accounts.roles import ROLE_DOCTOR, ROLE_HOSPITAL_ADMIN, ROLE_RECEPTIONIST
from apps.accounts.services import change_user_password
from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.utils import get_client_ip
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
from apps.patients.selectors import get_patient_profile_for_staff
from apps.portal.forms import StyledPasswordChangeForm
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

from .forms import (
    AdminExtraSessionForm,
    DepartmentForm,
    DoctorCreateForm,
    DoctorUpdateForm,
    HolidayForm,
    LeaveRequestForm,
    WeeklyScheduleForm,
)


@staff_2fa_required
def staff_home_view(request):
    roles = list(request.user.groups.values_list("name", flat=True))
    return render(
        request,
        "staffportal/home.html",
        {
            "roles": roles,
            "is_doctor": ROLE_DOCTOR in roles,
            "is_admin": ROLE_HOSPITAL_ADMIN in roles,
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
    return render(request, "staffportal/patient_detail.html", {"patient": patient})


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
