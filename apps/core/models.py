"""
Shared abstract base model used by all HMS apps.

Every model that inherits BaseModel gets:
  - UUID primary key (safe to expose in URLs)
  - created_at / updated_at timestamps
"""

import uuid

from django.db import models


class BaseModel(models.Model):
    """Abstract base model with UUID PK and automatic timestamps."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
