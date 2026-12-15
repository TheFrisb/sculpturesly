from collections.abc import Sequence
from typing import Any

from django import forms
from django.contrib import admin, messages
from django.db.models import QuerySet
from django.forms import ModelForm
from django.forms.models import BaseInlineFormSet
from django.http import HttpRequest

from common.exceptions import BusinessError
from common.forms import NORMALIZED_EMAILS
from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine
from orders.selectors import next_fulfillment_status
from orders.services import deliver_fulfillment, ship_fulfillment

FULFILLMENT_MOVES = {
    Fulfillment.Status.SHIPPED: ship_fulfillment,
    Fulfillment.Status.DELIVERED: deliver_fulfillment,
}


class FulfillmentForm(forms.ModelForm):
    """Fulfillment form limited to the current status and the next allowed one."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields.get("status")
        if not isinstance(field, forms.ChoiceField) or self.instance.order_id is None:
            return
        allowed = {
            self.instance.status,
            next_fulfillment_status(fulfillment=self.instance),
        }
        choices = [
            choice for choice in Fulfillment.Status.choices if choice[0] in allowed
        ]
        field.choices = choices
        field.disabled = len(choices) == 1


class OrderLineInline(admin.TabularInline):
    model = OrderLine
    extra = 0
    can_delete = False
    fields = [
        "variant",
        "product_name",
        "variant_name",
        "sku",
        "quantity",
        "quantity_fulfilled",
        "unit_price",
        "total_price",
        "is_shipping_required",
    ]
    readonly_fields = fields

    def has_add_permission(
        self, request: HttpRequest, obj: Order | None = None
    ) -> bool:
        return False


class FulfillmentInline(admin.TabularInline):
    model = Fulfillment
    form = FulfillmentForm
    extra = 0
    can_delete = False
    fields = [
        "supplier",
        "status",
        "supplier_reference",
        "carrier",
        "tracking_number",
        "tracking_url",
        "shipped_at",
    ]
    readonly_fields = ["supplier", "shipped_at"]
    show_change_link = True

    def has_add_permission(
        self, request: HttpRequest, obj: Order | None = None
    ) -> bool:
        return False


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
    readonly_fields = [
        "token",
        "status",
        "payment_status",
        "currency",
        "subtotal",
        "discount_code",
        "discount_amount",
        "shipping_price",
        "tax_amount",
        "total",
        "cancel_reason",
        "cart_restored_at",
    ]
    date_hierarchy = "created_at"
    formfield_overrides = NORMALIZED_EMAILS
    inlines = [OrderLineInline, FulfillmentInline, OrderEventInline]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: Order | None = None
    ) -> bool:
        return False

    def save_model(self, request, obj: Order, form: ModelForm, change: bool) -> None:
        if not change:
            super().save_model(request, obj, form, change)
        elif form.changed_data:
            obj.save(update_fields=[*form.changed_data, "last_updated_at"])

    def save_formset(
        self,
        request,
        form: ModelForm,
        formset: BaseInlineFormSet,
        change: bool,
    ) -> None:
        if formset.model is not Fulfillment:
            super().save_formset(request, form, formset, change)
            return
        formset.save(commit=False)
        for fulfillment, changed in formset.changed_objects:
            status = fulfillment.status
            _save_fulfillment_fields(fulfillment=fulfillment, changed=changed)
            if "status" in changed:
                _move_fulfillment(request, fulfillment=fulfillment, status=status)


class FulfillmentLineInline(admin.TabularInline):
    model = FulfillmentLine
    extra = 0
    can_delete = False
    fields = ["order_line", "stock", "quantity", "unit_cost_price"]
    readonly_fields = fields

    def has_add_permission(
        self, request: HttpRequest, obj: Fulfillment | None = None
    ) -> bool:
        return False


@admin.register(Fulfillment)
class FulfillmentAdmin(admin.ModelAdmin):
    form = FulfillmentForm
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
    autocomplete_fields = ["shipping_method"]
    readonly_fields = ["order", "supplier", "shipped_at"]
    date_hierarchy = "created_at"
    inlines = [FulfillmentLineInline]

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: Fulfillment | None = None
    ) -> bool:
        return False

    def save_model(
        self, request, obj: Fulfillment, form: ModelForm, change: bool
    ) -> None:
        _save_fulfillment_fields(fulfillment=obj, changed=form.changed_data)

    def save_related(
        self,
        request,
        form: ModelForm,
        formsets: list[BaseInlineFormSet],
        change: bool,
    ) -> None:
        super().save_related(request, form, formsets, change)
        if "status" in form.changed_data:
            _move_fulfillment(
                request,
                fulfillment=form.instance,
                status=form.cleaned_data["status"],
            )


def _save_fulfillment_fields(
    *, fulfillment: Fulfillment, changed: Sequence[str]
) -> None:
    """Save the changed fields except status, which only the services set."""
    fields = [name for name in changed if name != "status"]
    if fields:
        fulfillment.save(update_fields=[*fields, "last_updated_at"])


def _move_fulfillment(request, *, fulfillment: Fulfillment, status: str) -> None:
    """Ship or deliver through the service; show a BusinessError as an admin message."""
    move = FULFILLMENT_MOVES.get(status)
    if move is None:
        return
    try:
        move(fulfillment=fulfillment, user=request.user)
    except BusinessError as exc:
        messages.error(request, exc.messages[0])
