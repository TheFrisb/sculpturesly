from typing import Any

from django.contrib import admin
from django.db.models import Model
from django.forms import ModelForm
from django.http import HttpRequest

from common.forms import SlugRedirectForm
from common.slugs import remember_slug


class NoAddMixin:
    """Admin of rows that only the store's own code creates."""

    def has_add_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return False


class NoDeleteMixin:
    """Admin of rows that are never deleted by hand."""

    def has_delete_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return False


class ReadOnlyMixin(NoAddMixin):
    """Admin of rows that staff can look up and delete, but not write."""

    def has_change_permission(
        self, request: HttpRequest, obj: Model | None = None
    ) -> bool:
        return False


class FixedRowsInline(NoAddMixin, admin.TabularInline):
    """Inline of rows that only the store's own code creates and deletes."""

    extra = 0
    can_delete = False


class SlugRedirectMixin(admin.ModelAdmin):
    """Admin of a page whose former addresses lead to it.

    A form of its own extends SlugRedirectForm.
    """

    form = SlugRedirectForm

    def save_model(
        self, request: HttpRequest, obj: Any, form: ModelForm, change: bool
    ) -> None:
        """Save the page; a changed address keeps leading to it."""
        super().save_model(request, obj, form, change)
        old_slug = form.initial.get("slug", "") if change else ""
        remember_slug(row=obj, old_slug=old_slug)
