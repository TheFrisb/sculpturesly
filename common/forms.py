from collections.abc import Mapping
from typing import Any

from django import forms
from django.db import models

from common.emails import normalize_email


class NormalizedEmailField(forms.EmailField):
    """Email field that returns the address as it is stored and looked up."""

    def to_python(self, value: Any) -> str:
        return normalize_email(super().to_python(value) or "")


NORMALIZED_EMAILS: Mapping[type[models.Field], Mapping[str, Any]] = {
    models.EmailField: {"form_class": NormalizedEmailField}
}
