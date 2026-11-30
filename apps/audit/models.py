"""
Append-only AuditLog model.

Security invariants:
- Audit entries cannot be updated or deleted through the Django ORM.
- Store NO clinical / medical content in metadata.
"""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class AuditAction(models.TextChoices):
    USER_REGISTERED = "USER_REGISTERED", "User registered"
    EMAIL_VERIFIED = "EMAIL_VERIFIED", "Email verified"
    VERIFICATION_RESENT = "VERIFICATION_RESENT", "Verification email resent"
    LOGIN_SUCCESS = "LOGIN_SUCCESS", "Login succeeded"
    LOGIN_FAILED = "LOGIN_FAILED", "Login failed"
    LOGIN_LOCKED = "LOGIN_LOCKED", "Account locked out"
    LOGOUT = "LOGOUT", "Logout"
    SESSION_TIMED_OUT = "SESSION_TIMED_OUT", "Staff idle session timed out"
    PASSWORD_CHANGED = "PASSWORD_CHANGED", "Password changed"
    PASSWORD_RESET_REQUESTED = "PASSWORD_RESET_REQUESTED", "Password reset requested"
    PASSWORD_RESET_COMPLETED = "PASSWORD_RESET_COMPLETED", "Password reset completed"
    TWO_FACTOR_ENABLED = "TWO_FACTOR_ENABLED", "Two-factor authentication enabled"
    TWO_FACTOR_VERIFIED = "TWO_FACTOR_VERIFIED", "Two-factor authentication verified"
    TWO_FACTOR_FAILED = "TWO_FACTOR_FAILED", "Two-factor verification failed"
    ROLE_CHANGED = "ROLE_CHANGED", "User role changed"
    PATIENT_PROFILE_CREATED = "PATIENT_PROFILE_CREATED", "Patient profile created"
    PATIENT_PROFILE_UPDATED = "PATIENT_PROFILE_UPDATED", "Patient profile updated"
    PATIENT_RECORD_VIEWED = "PATIENT_RECORD_VIEWED", "Patient record viewed"
    STAFF_OVERRIDE = "STAFF_OVERRIDE", "Staff booking rule override"
    DATA_EXPORTED = "DATA_EXPORTED", "Report data exported"
    DEPARTMENT_SAVED = "DEPARTMENT_SAVED", "Department created or updated"
    DOCTOR_SAVED = "DOCTOR_SAVED", "Doctor profile created or updated"
    SCHEDULE_UPDATED = "SCHEDULE_UPDATED", "Doctor schedule updated"
    EXCEPTION_REQUESTED = "EXCEPTION_REQUESTED", "Schedule exception requested"
    EXCEPTION_REVIEWED = "EXCEPTION_REVIEWED", "Schedule exception reviewed"
    HOLIDAY_SAVED = "HOLIDAY_SAVED", "Holiday created or deleted"
    VISIT_NOTE_SAVED = "VISIT_NOTE_SAVED", "Visit note saved or finalised"
    VISIT_NOTE_AMENDED = "VISIT_NOTE_AMENDED", "Visit note amended"
    VISIT_NOTE_VIEWED = "VISIT_NOTE_VIEWED", "Visit note viewed"
    ACCOUNT_LINKED = "ACCOUNT_LINKED", "Online account linked to patient record"


class ImmutableAuditQuerySet(models.QuerySet):
    """Prevent bulk update or delete of audit log entries via the ORM."""

    def update(self, **kwargs):
        raise PermissionError("AuditLog entries are append-only and cannot be updated.")

    def delete(self):
        raise PermissionError("AuditLog entries are append-only and cannot be deleted.")


class ImmutableAuditManager(models.Manager):
    def get_queryset(self):
        return ImmutableAuditQuerySet(self.model, using=self._db)


class AuditLog(models.Model):
    """Append-only security and compliance audit entry."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="audit_logs",
    )
    action = models.CharField(max_length=64, choices=AuditAction.choices, db_index=True)
    object_type = models.CharField(max_length=64, blank=True, db_index=True)
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    metadata = models.JSONField(default=dict, blank=True)

    objects = ImmutableAuditManager()

    class Meta:
        db_table = "audit_log"
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["object_type", "object_id"]),
        ]

    def __str__(self) -> str:
        ts = self.timestamp.strftime("%Y-%m-%d %H:%M:%S")
        return f"{ts} {self.action} ({self.object_type}:{self.object_id})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("AuditLog entries are append-only and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AuditLog entries are append-only and cannot be deleted.")
