"""Patient profile models and concurrency-safe MRN counter."""

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class Sex(models.TextChoices):
    FEMALE = "FEMALE", "Female"
    MALE = "MALE", "Male"
    OTHER = "OTHER", "Other"
    PREFER_NOT_TO_SAY = "PREFER_NOT_TO_SAY", "Prefer not to say"


class BloodGroup(models.TextChoices):
    A_POS = "A+", "A+"
    A_NEG = "A-", "A-"
    B_POS = "B+", "B+"
    B_NEG = "B-", "B-"
    AB_POS = "AB+", "AB+"
    AB_NEG = "AB-", "AB-"
    O_POS = "O+", "O+"
    O_NEG = "O-", "O-"
    UNKNOWN = "UNKNOWN", "Unknown"


class PatientMRNCounter(models.Model):
    """Single-row sequence counter locked with select_for_update() to generate MRNs safely."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "patients_mrn_counter"

    def __str__(self) -> str:
        return f"MRN Counter ({self.last_number})"


class PatientProfile(BaseModel):
    """
    Patient record.

    user is optional (one-to-one) so walk-in patients do not require an online account.
    Never auto-link a new account to an existing walk-in profile by matching email/phone.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="patient_profile",
    )
    mrn = models.CharField(max_length=20, unique=True, db_index=True)
    name = models.CharField(max_length=255, db_index=True)
    date_of_birth = models.DateField(null=True, blank=True)
    sex = models.CharField(max_length=24, choices=Sex.choices, blank=True)
    phone = models.CharField(max_length=30, db_index=True)
    email = models.EmailField(blank=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    address = models.TextField(blank=True)
    emergency_contact = models.CharField(max_length=255, blank=True)
    blood_group = models.CharField(max_length=16, choices=BloodGroup.choices, blank=True)
    allergies = models.TextField(blank=True)

    class Meta:
        db_table = "patients_profile"
        ordering = ["name", "mrn"]

    def __str__(self) -> str:
        return f"{self.name} ({self.mrn})"
