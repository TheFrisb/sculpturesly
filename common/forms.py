from collections.abc import Mapping
from typing import Any

from django import forms
from django.db import models

from common.emails import normalize_email
from common.exceptions import FormerSlugTakenError
from common.slugs import find_moved


class NormalizedEmailField(forms.EmailField):
    """Email field that returns the address as it is stored and looked up."""

    def to_python(self, value: Any) -> str:
        return normalize_email(super().to_python(value) or "")


NORMALIZED_EMAILS: Mapping[type[models.Field], Mapping[str, Any]] = {
    models.EmailField: {"form_class": NormalizedEmailField}
}


class SlugRedirectForm(forms.ModelForm):
    """Form of a page that keeps its former addresses.

    A new address is refused while it leads to another page. The page's own former one
    can come back.
    """

    def clean_slug(self) -> str:
        slug = self.cleaned_data["slug"]
        if slug == self.initial.get("slug"):
            return slug
        others = type(self.instance)._default_manager.exclude(pk=self.instance.pk)
        page = find_moved(rows=others, slug=slug)
        if page is not None:
            raise FormerSlugTakenError(slug=slug, page=page)
        return slug
