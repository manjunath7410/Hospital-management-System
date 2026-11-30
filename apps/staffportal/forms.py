"""Forms for staff portal directory, schedules, leave, holidays, reception, doctor, and admin."""

from datetime import datetime

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from apps.accounts.roles import STAFF_ROLES
from apps.appointments.models import AppointmentStatus, BookingSource
from apps.audit.models import AuditAction
from apps.directory.models import Department, DoctorProfile
from apps.patients.models import BloodGroup, Sex
from apps.patients.selectors import list_linkable_online_users
from apps.portal.forms import _parse_iso_slot
from apps.scheduling.models import ExceptionType, Weekday
from apps.scheduling.slots import get_hospital_timezone

User = get_user_model()


class DepartmentForm(forms.Form):
    name = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )


class DoctorCreateForm(forms.Form):
    user = forms.ModelChoiceField(
        queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
        help_text="Select an active user account not yet linked to a doctor or patient profile.",
    )
    department = forms.ModelChoiceField(
        queryset=Department.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    qualifications = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    registration_number = forms.CharField(
        max_length=64,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    consultation_fee = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}),
    )
    slot_length_minutes = forms.IntegerField(
        min_value=5,
        max_value=180,
        initial=15,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    bio = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    accepts_online_booking = forms.BooleanField(
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = User.objects.filter(
            is_active=True,
            doctor_profile__isnull=True,
            patient_profile__isnull=True,
        ).order_by("full_name", "email")
        self.fields["department"].queryset = Department.objects.filter(is_active=True).order_by(
            "name"
        )


class DoctorUpdateForm(forms.Form):
    department = forms.ModelChoiceField(
        queryset=Department.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    qualifications = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    registration_number = forms.CharField(
        max_length=64,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    consultation_fee = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=0,
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}),
    )
    slot_length_minutes = forms.IntegerField(
        min_value=5,
        max_value=180,
        widget=forms.NumberInput(attrs={"class": "form-control"}),
    )
    bio = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    accepts_online_booking = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    is_active = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.order_by("name")


class WeeklyScheduleForm(forms.Form):
    weekday = forms.TypedChoiceField(
        choices=Weekday.choices,
        coerce=int,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    start_time = forms.TimeField(
        widget=forms.TimeInput(attrs={"class": "form-control", "type": "time"}),
    )
    end_time = forms.TimeField(
        widget=forms.TimeInput(attrs={"class": "form-control", "type": "time"}),
    )


class LeaveRequestForm(forms.Form):
    start_dt = forms.DateTimeField(
        label="Start (hospital time)",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={"class": "form-control", "type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
    )
    end_dt = forms.DateTimeField(
        label="End (hospital time)",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
        widget=forms.DateTimeInput(
            attrs={"class": "form-control", "type": "datetime-local"},
            format="%Y-%m-%dT%H:%M",
        ),
    )
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )

    def _localize(self, dt: datetime) -> datetime:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=get_hospital_timezone())
        return dt

    def clean(self):
        cleaned = super().clean()
        start_dt = cleaned.get("start_dt")
        end_dt = cleaned.get("end_dt")
        if start_dt and end_dt:
            s = self._localize(start_dt)
            e = self._localize(end_dt)
            if e <= s:
                self.add_error("end_dt", "End time must be after start time.")
            cleaned["start_dt"] = s
            cleaned["end_dt"] = e
        return cleaned


class AdminExtraSessionForm(LeaveRequestForm):
    exception_type = forms.ChoiceField(
        choices=ExceptionType.choices,
        initial=ExceptionType.EXTRA_SESSION,
        widget=forms.Select(attrs={"class": "form-select"}),
    )


class HolidayForm(forms.Form):
    date = forms.DateField(
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    name = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )


class StaffPatientForm(forms.Form):
    """Create or edit a patient profile from reception or hospital admin."""

    name = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    date_of_birth = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    sex = forms.ChoiceField(
        required=False,
        choices=[("", "---")] + list(Sex.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    phone = forms.CharField(
        max_length=30,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    email = forms.EmailField(
        required=False,
        widget=forms.EmailInput(attrs={"class": "form-control"}),
    )
    blood_group = forms.ChoiceField(
        required=False,
        choices=[("", "---")] + list(BloodGroup.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    allergies = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )
    emergency_contact = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    address = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )


class LinkOnlineAccountForm(forms.Form):
    online_user = forms.ModelChoiceField(
        queryset=User.objects.none(),
        label="Verified Patient Account",
        widget=forms.Select(attrs={"class": "form-select"}),
        help_text="Only active patient accounts with no existing appointments can be linked.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["online_user"].queryset = list_linkable_online_users()


class StaffBookAppointmentForm(forms.Form):
    doctor = forms.ModelChoiceField(
        queryset=DoctorProfile.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    date = forms.DateField(
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    slot_start = forms.CharField(
        error_messages={"required": "Please select an available slot."},
    )
    source = forms.ChoiceField(
        choices=[
            (BookingSource.WALK_IN, "Walk-in"),
            (BookingSource.PHONE, "Phone"),
        ],
        initial=BookingSource.WALK_IN,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    reason = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )
    override_limits = forms.BooleanField(
        required=False,
        label="Override patient booking limits (requires reason)",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    override_reason = forms.CharField(
        required=False,
        max_length=500,
        label="Override reason",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["doctor"].queryset = (
            DoctorProfile.objects.select_related("user", "department")
            .filter(is_active=True, department__is_active=True)
            .order_by("user__full_name")
        )

    def clean_slot_start(self) -> datetime:
        return _parse_iso_slot(self.cleaned_data["slot_start"])

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("override_limits") and not (cleaned.get("override_reason") or "").strip():
            self.add_error(
                "override_reason", "An override reason is required when overriding limits."
            )
        return cleaned


class StaffRescheduleForm(forms.Form):
    date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    slot_start = forms.CharField(
        error_messages={"required": "Please select a new time slot."},
    )
    override_cutoff = forms.BooleanField(
        required=False,
        label="Override reschedule cut-off (requires reason)",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    override_reason = forms.CharField(
        required=False,
        max_length=500,
        label="Override reason",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    def clean_slot_start(self) -> datetime:
        return _parse_iso_slot(self.cleaned_data["slot_start"])

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("override_cutoff") and not (cleaned.get("override_reason") or "").strip():
            self.add_error(
                "override_reason",
                "An override reason is required when overriding the cut-off.",
            )
        return cleaned


class StaffCancelForm(forms.Form):
    reason = forms.CharField(
        max_length=500,
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )
    override_cutoff = forms.BooleanField(
        required=False,
        label="Override cancellation cut-off (requires reason)",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    override_reason = forms.CharField(
        required=False,
        max_length=500,
        label="Override reason",
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("override_cutoff") and not (cleaned.get("override_reason") or "").strip():
            self.add_error(
                "override_reason",
                "An override reason is required when overriding the cut-off.",
            )
        return cleaned


class VisitNoteForm(forms.Form):
    symptoms = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    diagnosis = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )
    clinical_notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}),
    )
    advice = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )
    follow_up_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )


class PrescriptionItemForm(forms.Form):
    medicine = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    dose = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    frequency = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    duration = forms.CharField(
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    instructions = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )


class NoteAmendmentForm(forms.Form):
    text = forms.CharField(
        label="Amendment Text",
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    reason = forms.CharField(
        label="Reason for Amendment",
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )


STAFF_ROLE_CHOICES = [(r, r.replace("_", " ").title()) for r in STAFF_ROLES]


class StaffUserCreateForm(forms.Form):
    full_name = forms.CharField(
        max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={"class": "form-control"}),
    )
    phone = forms.CharField(
        max_length=30,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )
    password1 = forms.CharField(
        label="Temporary Password",
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
    )
    password2 = forms.CharField(
        label="Confirm Password",
        widget=forms.PasswordInput(attrs={"class": "form-control"}),
    )
    roles = forms.MultipleChoiceField(
        choices=STAFF_ROLE_CHOICES,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )

    def clean_email(self) -> str:
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("A user with this email already exists.")
        return email

    def clean(self):
        cleaned = super().clean()
        p1 = cleaned.get("password1")
        p2 = cleaned.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Passwords do not match.")
        elif p1:
            try:
                validate_password(p1)
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned


class StaffUserUpdateForm(forms.Form):
    roles = forms.MultipleChoiceField(
        required=False,
        choices=STAFF_ROLE_CHOICES,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )
    is_active = forms.BooleanField(
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )


class AppointmentReportFilterForm(forms.Form):
    start_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    end_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    department = forms.ModelChoiceField(
        required=False,
        queryset=Department.objects.none(),
        empty_label="All departments",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    doctor = forms.ModelChoiceField(
        required=False,
        queryset=DoctorProfile.objects.none(),
        empty_label="All doctors",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    status = forms.ChoiceField(
        required=False,
        choices=[("", "All statuses")] + list(AppointmentStatus.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    source = forms.ChoiceField(
        required=False,
        choices=[("", "All sources")] + list(BookingSource.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.order_by("name")
        self.fields["doctor"].queryset = DoctorProfile.objects.select_related(
            "user", "department"
        ).order_by("user__full_name")


class AuditLogFilterForm(forms.Form):
    action = forms.ChoiceField(
        required=False,
        choices=[("", "All actions")] + list(AuditAction.choices),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    object_type = forms.CharField(
        required=False,
        max_length=64,
        widget=forms.TextInput(
            attrs={"class": "form-control", "placeholder": "e.g. Appointment, VisitNote"}
        ),
    )
    actor = forms.CharField(
        required=False,
        max_length=120,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Email or name"}),
    )
    start_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    end_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
