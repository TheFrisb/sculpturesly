from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from common.forms import NORMALIZED_EMAILS
from discounts.models import Voucher, VoucherUse


class VoucherUseInline(admin.TabularInline):
    model = VoucherUse
    extra = 0
    can_delete = False
    fields = ["order", "user", "created_at"]
    readonly_fields = fields

    def has_add_permission(
        self, request: HttpRequest, obj: Voucher | None = None
    ) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[VoucherUse]:
        return super().get_queryset(request).select_related("order", "user")


@admin.register(Voucher)
class VoucherAdmin(admin.ModelAdmin):
    list_display = [
        "code",
        "kind",
        "value",
        "min_subtotal",
        "starts_at",
        "ends_at",
        "usage_limit",
        "is_active",
    ]
    list_filter = ["kind", "is_active"]
    search_fields = ["code", "email"]
    formfield_overrides = NORMALIZED_EMAILS
    inlines = [VoucherUseInline]
