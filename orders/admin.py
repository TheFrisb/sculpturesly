from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine


class OrderLineInline(admin.TabularInline):
    model = OrderLine
    extra = 0
    autocomplete_fields = ["variant"]
    readonly_fields = ["total_price"]


class FulfillmentInline(admin.TabularInline):
    model = Fulfillment
    extra = 0
    fields = [
        "supplier",
        "status",
        "carrier",
        "tracking_number",
        "tracking_url",
        "shipped_at",
    ]
    autocomplete_fields = ["supplier"]
    show_change_link = True


class OrderEventInline(admin.TabularInline):
    model = OrderEvent
    extra = 0
    can_delete = False
    fields = ["created_at", "kind", "message", "user"]
    readonly_fields = fields

    def has_add_permission(
        self, request: HttpRequest, obj: Order | None = None
    ) -> bool:
        return False

    def get_queryset(self, request: HttpRequest) -> QuerySet[OrderEvent]:
        return super().get_queryset(request).select_related("user")


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = [
        "__str__",
        "email",
        "status",
        "payment_status",
        "total",
        "currency",
        "created_at",
    ]
    list_filter = ["status", "payment_status"]
    search_fields = ["token", "email", "user__email", "discount_code"]
    autocomplete_fields = ["user", "shipping_address", "billing_address"]
    readonly_fields = ["token"]
    date_hierarchy = "created_at"
    inlines = [OrderLineInline, FulfillmentInline, OrderEventInline]


class FulfillmentLineInline(admin.TabularInline):
    model = FulfillmentLine
    extra = 0
    autocomplete_fields = ["stock"]
    raw_id_fields = ["order_line"]


@admin.register(Fulfillment)
class FulfillmentAdmin(admin.ModelAdmin):
    list_display = [
        "__str__",
        "order",
        "supplier",
        "status",
        "carrier",
        "tracking_number",
        "shipped_at",
    ]
    list_filter = ["status", "supplier"]
    list_select_related = ["order", "supplier"]
    search_fields = [
        "tracking_number",
        "supplier_reference",
        "order__email",
        "order__token",
    ]
    autocomplete_fields = ["order", "supplier", "shipping_method"]
    date_hierarchy = "created_at"
    inlines = [FulfillmentLineInline]
