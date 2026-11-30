"""Department and DoctorProfile models."""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.core.models import BaseModel


class Department(BaseModel):
    """Medical department (e.g. Cardiology, General Medicine)."""

    name = models.CharField(max_length=120, unique=True, db_index=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        db_table = "directory_department"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class DoctorProfile(BaseModel):
    """Doctor profile linked one-to-one to a staff User account."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="doctor_profile",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="doctors",
    )
    qualifications = models.CharField(max_length=255)
    registration_number = models.CharField(max_length=64, unique=True, db_index=True)
    consultation_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    slot_length_minutes = models.PositiveSmallIntegerField(
        default=15,
        validators=[MinValueValidator(5), MaxValueValidator(180)],
    )
    bio = models.TextField(blank=True)
    accepts_online_booking = models.BooleanField(default=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        db_table = "directory_doctor"
        ordering = ["user__full_name", "registration_number"]

    def __str__(self) -> str:
        return f"Dr. {self.user.full_name} ({self.department.name})"
