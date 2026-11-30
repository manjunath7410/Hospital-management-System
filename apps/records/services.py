"""Write services for VisitNote drafting, finalisation, prescriptions, and amendments."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.models import AuditAction
from apps.audit.services import log_audit_event

from .models import NoteAmendment, PrescriptionItem, VisitNote


def save_visit_note_draft(
    *,
    appointment,
    doctor_user,
    symptoms: str = "",
    diagnosis: str = "",
    clinical_notes: str = "",
    advice: str = "",
    follow_up_date=None,
    ip_address: str | None = None,
) -> VisitNote:
    """Create or update a draft VisitNote for an appointment belonging to doctor_user."""
    if appointment.doctor.user_id != doctor_user.id:
        raise ValidationError("Only the assigned doctor may edit this visit note.")

    with transaction.atomic():
        note = VisitNote.objects.select_for_update().filter(appointment=appointment).first()
        if note is None:
            note = VisitNote.objects.create(
                appointment=appointment,
                symptoms=symptoms.strip(),
                diagnosis=diagnosis.strip(),
                clinical_notes=clinical_notes.strip(),
                advice=advice.strip(),
                follow_up_date=follow_up_date,
            )
        else:
            if note.is_finalised:
                raise ValidationError(
                    "Finalised visit notes cannot be edited; add an amendment instead."
                )
            note.symptoms = symptoms.strip()
            note.diagnosis = diagnosis.strip()
            note.clinical_notes = clinical_notes.strip()
            note.advice = advice.strip()
            note.follow_up_date = follow_up_date
            note.save(
                update_fields=[
                    "symptoms",
                    "diagnosis",
                    "clinical_notes",
                    "advice",
                    "follow_up_date",
                    "updated_at",
                ]
            )
        log_audit_event(
            action=AuditAction.VISIT_NOTE_SAVED,
            actor=doctor_user,
            object_type="VisitNote",
            object_id=str(note.id),
            ip_address=ip_address,
            metadata={"finalised": False},
        )
    return note


def finalise_visit_note(
    *,
    visit_note: VisitNote,
    doctor_user,
    ip_address: str | None = None,
) -> VisitNote:
    """Lock a draft VisitNote permanently by stamping finalised_at."""
    if visit_note.appointment.doctor.user_id != doctor_user.id:
        raise ValidationError("Only the assigned doctor may finalise this visit note.")

    with transaction.atomic():
        locked = VisitNote.objects.select_for_update().get(pk=visit_note.pk)
        if locked.is_finalised:
            raise ValidationError("Visit note is already finalised.")
        locked.finalised_at = timezone.now()
        locked.save(update_fields=["finalised_at", "updated_at"])
        log_audit_event(
            action=AuditAction.VISIT_NOTE_SAVED,
            actor=doctor_user,
            object_type="VisitNote",
            object_id=str(locked.id),
            ip_address=ip_address,
            metadata={"finalised": True},
        )
    return locked


def add_prescription_item(
    *,
    visit_note: VisitNote,
    doctor_user,
    medicine: str,
    dose: str,
    frequency: str,
    duration: str,
    instructions: str = "",
) -> PrescriptionItem:
    if visit_note.appointment.doctor.user_id != doctor_user.id:
        raise ValidationError("Only the assigned doctor may add prescriptions.")

    with transaction.atomic():
        locked = VisitNote.objects.select_for_update().get(pk=visit_note.pk)
        if locked.is_finalised:
            raise ValidationError("Cannot add prescription items to a finalised note.")
        return PrescriptionItem.objects.create(
            visit_note=locked,
            medicine=medicine.strip(),
            dose=dose.strip(),
            frequency=frequency.strip(),
            duration=duration.strip(),
            instructions=instructions.strip(),
        )


def add_note_amendment(
    *,
    visit_note: VisitNote,
    author,
    text: str,
    reason: str,
    ip_address: str | None = None,
) -> NoteAmendment:
    if visit_note.appointment.doctor.user_id != author.id:
        raise ValidationError("Only the assigned doctor may amend this visit note.")

    with transaction.atomic():
        locked = VisitNote.objects.select_for_update().get(pk=visit_note.pk)
        if not locked.is_finalised:
            raise ValidationError("Only finalised visit notes require amendments.")
        amendment = NoteAmendment.objects.create(
            visit_note=locked,
            author=author,
            text=text.strip(),
            reason=reason.strip(),
        )
        log_audit_event(
            action=AuditAction.VISIT_NOTE_AMENDED,
            actor=author,
            object_type="VisitNote",
            object_id=str(locked.id),
            ip_address=ip_address,
        )
    return amendment
