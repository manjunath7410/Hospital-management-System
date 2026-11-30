"""Staff portal views (protected by Staff2FAAndTimeoutMiddleware + role decorators)."""

from django.contrib import messages
from django.shortcuts import redirect, render

from apps.accounts.decorators import role_required, staff_2fa_required
from apps.accounts.roles import ROLE_HOSPITAL_ADMIN, ROLE_RECEPTIONIST
from apps.accounts.services import change_user_password
from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event
from apps.core.utils import get_client_ip
from apps.patients.selectors import get_patient_profile_for_staff
from apps.portal.forms import StyledPasswordChangeForm


@staff_2fa_required
def staff_home_view(request):
    roles = list(request.user.groups.values_list("name", flat=True))
    return render(request, "staffportal/home.html", {"roles": roles})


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
