from django.contrib import admin
from django.db.models import Q, QuerySet
from django.http import HttpRequest

from orders.models import Order
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent


class NeedsRefundFilter(admin.SimpleListFilter):
    title = "needs a refund"
    parameter_name = "needs_refund"

    def lookups(self, request: HttpRequest, model_admin: admin.ModelAdmin) -> list:
        return [("yes", "Paid for a canceled order, or not the order's total")]

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[Payment]
    ) -> QuerySet[Payment]:
        if self.value() == "yes":
            return queryset.filter(
                Q(status=Payment.Status.PAID, order__status=Order.Status.CANCELED)
                | Q(status=Payment.Status.PARTIALLY_PAID)
            )
        return queryset


class PaymentEventInline(admin.TabularInline):
    model = PaymentEvent
    extra = 0
    can_delete = False
    fields = ["created_at", "kind", "amount", "provider_reference", "message"]
    readonly_fields = fields

    def has_add_permission(
        self, request: HttpRequest, obj: Payment | None = None
    ) -> bool:
        return False


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = [
        "token",
        "order",
        "provider",
        "status",
        "amount",
        "paid_amount",
        "refunded_amount",
        "currency",
        "created_at",
    ]
    list_filter = [NeedsRefundFilter, "status", "provider"]
    list_select_related = ["order"]
    search_fields = ["token", "provider_reference", "order__email", "order__token"]
    date_hierarchy = "created_at"
    inlines = [PaymentEventInline]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: Payment | None = None
    ) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: Payment | None = None
    ) -> bool:
        return False


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ["provider_reference", "email", "user", "provider", "created_at"]
    list_filter = ["provider"]
    list_select_related = ["user"]
    search_fields = ["provider_reference", "email", "user__email"]
    autocomplete_fields = ["user"]
    readonly_fields = ["provider", "provider_reference"]
    date_hierarchy = "created_at"


@admin.register(WebhookEvent)
class WebhookEventAdmin(admin.ModelAdmin):
    list_display = ["event_id", "provider", "event_type", "received_at", "processed_at"]
    list_filter = ["provider", "event_type"]
    search_fields = ["event_id", "event_type"]
    date_hierarchy = "received_at"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: WebhookEvent | None = None
    ) -> bool:
        return False
