"""Patient portal views (thin: authenticate, authorise, validate, call service, render)."""

from django.contrib import messages
from django.shortcuts import redirect, render

from apps.accounts.decorators import patient_required
from apps.accounts.services import change_user_password
from apps.core.utils import get_client_ip
from apps.patients.selectors import get_patient_profile_for_user
from apps.patients.services import update_own_patient_contact

from .forms import PatientContactForm, StyledPasswordChangeForm


def home_view(request):
    return render(request, "portal/home.html")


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
