"""Patient portal views (thin: authenticate, authorise, validate, call service, render)."""

from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import redirect, render
from django.utils import timezone

from apps.accounts.decorators import patient_required
from apps.accounts.services import change_user_password
from apps.core.utils import get_client_ip
from apps.directory.selectors import (
    get_public_doctor_by_uuid,
    list_active_departments,
    list_public_doctors,
)
from apps.patients.selectors import get_patient_profile_for_user
from apps.patients.services import update_own_patient_contact
from apps.scheduling.selectors import list_weekly_schedules_for_doctor
from apps.scheduling.slots import generate_slots_for_date, get_hospital_timezone

from .forms import PatientContactForm, StyledPasswordChangeForm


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
    return render(request, "portal/dashboard.html", {"profile": profile})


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
