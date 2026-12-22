from django.contrib import admin
from django.db.models import Model
from django.http import HttpRequest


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
