"""Clinical records models: VisitNote, PrescriptionItem, and NoteAmendment."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.core.models import BaseModel


class VisitNote(BaseModel):
    """
    Doctor's clinical consultation note for an appointment.

    Drafts may be edited; once finalised_at is set, the VisitNote becomes immutable.
    """

    appointment = models.OneToOneField(
        "appointments.Appointment",
        on_delete=models.PROTECT,
        related_name="visit_note",
    )
    symptoms = models.TextField(blank=True)
    diagnosis = models.TextField(blank=True)
    clinical_notes = models.TextField(blank=True)
    advice = models.TextField(blank=True)
    follow_up_date = models.DateField(null=True, blank=True)
    finalised_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        db_table = "records_visit_note"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._loaded_finalised_at = self.finalised_at

    def __str__(self) -> str:
        state = "Finalised" if self.finalised_at else "Draft"
        return f"VisitNote ({state}) for {self.appointment.ref_code}"

    @property
    def is_finalised(self) -> bool:
        return self.finalised_at is not None

    def save(self, *args, **kwargs):
        if not self._state.adding and self._loaded_finalised_at is not None:
            raise ValidationError(
                "Finalised visit notes are immutable; add a NoteAmendment instead."
            )
        super().save(*args, **kwargs)
        self._loaded_finalised_at = self.finalised_at

    def delete(self, *args, **kwargs):
        raise PermissionError("Visit notes cannot be deleted.")


class PrescriptionItem(BaseModel):
    """Free-text prescription entry linked to a VisitNote (no clinical suggestions)."""

    visit_note = models.ForeignKey(
        VisitNote,
        on_delete=models.PROTECT,
        related_name="prescription_items",
    )
    medicine = models.CharField(max_length=255)
    dose = models.CharField(max_length=120)
    frequency = models.CharField(max_length=120)
    duration = models.CharField(max_length=120)
    instructions = models.TextField(blank=True)

    class Meta:
        db_table = "records_prescription_item"
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.medicine} ({self.dose})"


class NoteAmendment(BaseModel):
    """Append-only correction/addendum to a finalised VisitNote."""

    visit_note = models.ForeignKey(
        VisitNote,
        on_delete=models.PROTECT,
        related_name="amendments",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="note_amendments",
    )
    text = models.TextField()
    reason = models.TextField()

    class Meta:
        db_table = "records_note_amendment"
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"Amendment on {self.visit_note.appointment.ref_code}"
