from contextlib import suppress

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.text import Truncator

from common.admin import FixedRowsInline, NoAddMixin, NoDeleteMixin, ReadOnlyMixin
from notifications.selectors import NEEDS_REFUND
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent
from payments.services import process_webhook_event

FAILURE_LENGTH = 80


class NeedsRefundFilter(admin.SimpleListFilter):
    """Filter for payments whose money the store must return by hand.

    Paid payments of canceled orders, second payments of an order another payment
    already paid, and payments of a wrong amount, which stay listed until they are
    refunded in full.
    """

    title = "needs a refund"
    parameter_name = "needs_refund"

    def lookups(self, request: HttpRequest, model_admin: admin.ModelAdmin) -> list:
        return [("yes", "Paid for a canceled order, paid twice, or not the total")]

    def queryset(
        self, request: HttpRequest, queryset: QuerySet[Payment]
    ) -> QuerySet[Payment]:
        if self.value() == "yes":
            return queryset.filter(NEEDS_REFUND)
        return queryset


class PaymentEventInline(FixedRowsInline):
    model = PaymentEvent
    fields = ["created_at", "kind", "amount", "provider_reference", "message"]
    readonly_fields = fields


@admin.register(Payment)
class PaymentAdmin(ReadOnlyMixin, NoDeleteMixin, admin.ModelAdmin):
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
class WebhookEventAdmin(NoAddMixin, admin.ModelAdmin):
    list_display = [
        "event_id",
        "provider",
        "event_type",
        "received_at",
        "processed_at",
        "failure",
    ]
    list_filter = [
        ("processed_at", admin.EmptyFieldListFilter),
        ("error", admin.EmptyFieldListFilter),
        "provider",
        "event_type",
    ]
    search_fields = ["event_id", "event_type"]
    date_hierarchy = "received_at"
    actions = ["process_again"]

    @admin.display(description="Error")
    def failure(self, event: WebhookEvent) -> str:
        return Truncator(event.error).chars(FAILURE_LENGTH)

    def has_process_permission(self, request: HttpRequest) -> bool:
        return super().has_change_permission(request)

    @admin.action(
        description="Process again (unprocessed events only)", permissions=["process"]
    )
    def process_again(self, request, queryset: QuerySet[WebhookEvent]) -> None:
        waiting = queryset.filter(processed_at=None).exclude(payload={})
        applied = 0
        for event in waiting:
            with suppress(Exception):
                process_webhook_event(event=event)
                applied += 1
        self.message_user(
            request, f"Processed {applied} of {len(waiting)} unprocessed events."
        )

    def has_change_permission(
        self, request: HttpRequest, obj: WebhookEvent | None = None
    ) -> bool:
        return False
