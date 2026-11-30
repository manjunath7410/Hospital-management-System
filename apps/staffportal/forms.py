"""Forms for staff portal directory, schedules, leave, and holidays."""

from datetime import datetime

from django import forms
from django.contrib.auth import get_user_model

from apps.directory.models import Department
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
