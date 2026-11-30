"""Read selectors for VisitNotes with strict ownership and finalisation scoping."""

from django.db.models import Q, QuerySet
from django.http import Http404
from django.utils import timezone

from apps.appointments.models import Appointment, AppointmentStatus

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


def doctor_has_active_or_upcoming_appointment(*, doctor, patient) -> bool:
    """Return True if patient has an upcoming or active appointment with doctor."""
    now_utc = timezone.now()
    return (
        Appointment.objects.filter(
            doctor=doctor,
            patient=patient,
        )
        .filter(
            Q(status__in=[AppointmentStatus.CHECKED_IN, AppointmentStatus.IN_CONSULTATION])
            | Q(status=AppointmentStatus.SCHEDULED, end_at__gt=now_utc)
        )
        .exists()
    )


def list_visible_visit_notes_for_doctor(*, patient, doctor) -> QuerySet[VisitNote]:
    """
    Return finalised VisitNotes for patient visible to doctor:
      - Always includes notes from doctor's own appointments with this patient.
      - Includes other doctors' finalised notes ONLY while patient has an active or
        upcoming appointment with doctor.
    """
    qs = (
        VisitNote.objects.filter(
            appointment__patient=patient,
            finalised_at__isnull=False,
        )
        .select_related(
            "appointment",
            "appointment__doctor",
            "appointment__doctor__user",
            "appointment__doctor__department",
        )
        .prefetch_related("prescription_items", "amendments", "amendments__author")
        .order_by("-appointment__start_at")
    )
    if doctor_has_active_or_upcoming_appointment(doctor=doctor, patient=patient):
        return qs
    return qs.filter(appointment__doctor=doctor)
