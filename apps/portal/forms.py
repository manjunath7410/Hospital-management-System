"""Forms for the patient portal."""

from django import forms
from django.contrib.auth.forms import PasswordChangeForm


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
