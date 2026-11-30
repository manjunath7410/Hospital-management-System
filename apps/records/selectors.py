"""Read selectors for VisitNotes with strict ownership and finalisation scoping."""

from django.http import Http404

from .models import VisitNote


def get_finalised_visit_note_for_patient(*, appointment_id, patient) -> VisitNote:
    """
    Return the finalised VisitNote for an appointment belonging to patient, or raise Http404.

    Draft notes (finalised_at is None) and other patients' notes are strictly hidden (404).
    """
    try:
        return (
            VisitNote.objects.select_related(
                "appointment",
                "appointment__patient",
                "appointment__doctor",
                "appointment__doctor__user",
                "appointment__doctor__department",
            )
            .prefetch_related("prescription_items", "amendments", "amendments__author")
            .get(
                appointment_id=appointment_id,
                appointment__patient=patient,
                finalised_at__isnull=False,
            )
        )
    except VisitNote.DoesNotExist as exc:
        raise Http404("Finalised visit note not found.") from exc
