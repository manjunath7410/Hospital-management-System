"""Forms for the patient portal."""

from datetime import date, datetime

from django import forms
from django.contrib.auth.forms import PasswordChangeForm
from django.utils.dateparse import parse_datetime


def _parse_iso_slot(raw: str) -> datetime:
    dt = parse_datetime((raw or "").strip())
    if dt is None or dt.tzinfo is None:
        raise forms.ValidationError("Invalid time slot selection.")
    return dt


class PatientContactForm(forms.Form):
    phone = forms.CharField(
        max_length=30,
        widget=forms.TextInput(attrs={"class": "form-control", "autocomplete": "tel"}),
    )
    address = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    emergency_contact = forms.CharField(
        max_length=255,
        required=False,
        widget=forms.TextInput(attrs={"class": "form-control"}),
    )


class StyledPasswordChangeForm(PasswordChangeForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "form-control"


class SlotSelectionForm(forms.Form):
    date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    slot_start = forms.CharField(
        error_messages={"required": "Please select an available time slot."},
    )
    reason = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "Optional brief reason for visit (e.g. routine checkup)",
            }
        ),
    )

    def clean_slot_start(self) -> datetime:
        return _parse_iso_slot(self.cleaned_data["slot_start"])


class BookingConfirmForm(forms.Form):
    slot_start = forms.CharField(widget=forms.HiddenInput())
    reason = forms.CharField(
        required=False,
        max_length=500,
        widget=forms.HiddenInput(),
    )
    idempotency_key = forms.CharField(
        max_length=64,
        widget=forms.HiddenInput(),
    )

    def clean_slot_start(self) -> datetime:
        return _parse_iso_slot(self.cleaned_data["slot_start"])


class RescheduleSlotForm(forms.Form):
    date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    slot_start = forms.CharField(
        error_messages={"required": "Please select a new time slot."},
    )

    def clean_slot_start(self) -> datetime:
        return _parse_iso_slot(self.cleaned_data["slot_start"])


class CancelAppointmentForm(forms.Form):
    reason = forms.CharField(
        required=False,
        max_length=500,
        label="Cancellation reason (optional)",
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 2}),
    )


def parse_target_date(raw_date: str | None, *, default_date: date) -> date:
    if not raw_date:
        return default_date
    try:
        return date.fromisoformat(raw_date.strip())
    except ValueError:
        return default_date
