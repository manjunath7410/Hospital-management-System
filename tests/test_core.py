"""Tests for core abstract BaseModel."""

import uuid

from django.db import models

from apps.core.models import BaseModel


def test_base_model_is_abstract_with_uuid_and_timestamps():
    assert BaseModel._meta.abstract is True
    id_field = BaseModel._meta.get_field("id")
    assert isinstance(id_field, models.UUIDField)
    assert id_field.primary_key is True
    assert id_field.default == uuid.uuid4
    assert id_field.editable is False

    created_field = BaseModel._meta.get_field("created_at")
    assert isinstance(created_field, models.DateTimeField)
    assert created_field.auto_now_add is True

    updated_field = BaseModel._meta.get_field("updated_at")
    assert isinstance(updated_field, models.DateTimeField)
    assert updated_field.auto_now is True
