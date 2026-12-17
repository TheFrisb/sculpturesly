from contextlib import suppress

from django.contrib import admin
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.http import HttpRequest
from django.utils.text import Truncator

from orders.models import Order
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent
from payments.services import process_webhook_event

FAILURE_LENGTH = 80
PAID_BEFORE = Exists(
    Payment.objects.filter(
        order=OuterRef("order"),
        status__in=(
            Payment.Status.PAID,
            Payment.Status.PARTIALLY_REFUNDED,
            Payment.Status.REFUNDED,
        ),
        completed_at__lt=OuterRef("completed_at"),
    )
)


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
            return queryset.filter(
                Q(status=Payment.Status.PAID, order__status=Order.Status.CANCELED)
                | Q(status=Payment.Status.PARTIALLY_PAID)
                | Q(
                    status=Payment.Status.PARTIALLY_REFUNDED,
                    order__payment_status=Order.PaymentStatus.UNPAID,
                )
                | Q(PAID_BEFORE, status=Payment.Status.PAID)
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

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: WebhookEvent | None = None
    ) -> bool:
        return False
