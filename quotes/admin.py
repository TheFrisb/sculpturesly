from decimal import Decimal
from typing import Any

from django import forms
from django.contrib import admin, messages
from django.forms import ModelForm
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from common.admin import FixedRowsInline, NoAddMixin
from common.exceptions import BusinessError
from quotes.models import Quote, QuoteLine
from quotes.services import refuse_quote, send_price
from suppliers.services import set_variant_weight

SEND = "send"
REFUSE = "refuse"
PRICE_FIELDS = (
    "delivery_price",
    "delivery_cost",
    "min_days",
    "max_days",
    "return_cost",
)
ANSWER_FIELDS = (*PRICE_FIELDS, "message")


class QuoteForm(forms.ModelForm):
    """The store's answer to a request; nothing reaches the buyer without a choice."""

    answer = forms.ChoiceField(
        choices=[
            ("", "Keep for later, send nothing"),
            (SEND, "Email the price to the buyer"),
            (REFUSE, "Email the buyer that it cannot be delivered"),
        ],
        required=False,
    )

    class Meta:
        model = Quote
        fields = ANSWER_FIELDS
        labels = {
            "delivery_price": "Delivery price, VAT included",
            "delivery_cost": "What the delivery costs the store",
            "min_days": "Fewest working days from payment to delivery",
            "max_days": "Most working days from payment to delivery",
            "return_cost": "What a return costs the buyer",
            "message": "Message to the buyer",
        }
        help_texts = {
            "delivery_price": "Leave this, the cost and the days empty to use the "
            "parcel price, once every piece has a weight of 30 kg or less.",
            "return_cost": "Needed for a piece over 30 kg: EU law wants it stated "
            "before the order.",
            "message": "Shown with the price, such as whether the piece is carried "
            "inside or left at the kerb.",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for name in ("delivery_price", "delivery_cost", "min_days", "max_days"):
            if name in self.fields:
                self.fields[name].required = False


class QuoteLineForm(forms.ModelForm):
    """A piece of the request, whose missing weight can be entered here."""

    weight_kg = forms.DecimalField(
        label="Weight in kg",
        min_value=Decimal("0.01"),
        max_value=Decimal(5000),
        decimal_places=2,
        required=False,
        help_text="Stored on the piece, for every later buyer too.",
    )

    class Meta:
        model = QuoteLine
        fields = ("is_left_out",)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.variant.weight_grams:
            weight = Decimal(self.instance.variant.weight_grams) / 1000
            self.fields["weight_kg"].initial = weight


class QuoteLineInline(FixedRowsInline):
    model = QuoteLine
    form = QuoteLineForm
    fields = ["piece", "quantity", "unit_price", "weight_kg", "is_left_out"]
    readonly_fields = ["piece", "quantity", "unit_price"]

    def get_queryset(self, request: HttpRequest):
        return super().get_queryset(request).select_related("variant__product")

    @admin.display(description="Piece")
    def piece(self, line: QuoteLine) -> str:
        variant = line.variant
        return format_html(
            '<a href="{}">{}</a> ({}, {})',
            reverse("admin:catalog_product_change", args=[variant.product_id]),
            variant.product.name,
            variant.sku,
            variant.price,
        )


@admin.register(Quote)
class QuoteAdmin(NoAddMixin, admin.ModelAdmin):
    form = QuoteForm
    list_display = [
        "__str__",
        "status",
        "due_on",
        "country",
        "postal_code",
        "delivery_price",
        "expires_on",
        "created_at",
    ]
    list_filter = ["status"]
    search_fields = ["email", "company", "postal_code", "lines__variant__sku"]
    date_hierarchy = "created_at"
    readonly_fields = [
        "status",
        "email",
        "country",
        "postal_code",
        "company",
        "vat_number",
        "note",
        "due_on",
        "expires_on",
        "link",
        "ordered",
    ]
    fieldsets = [
        (
            "Request",
            {
                "fields": [
                    "status",
                    "due_on",
                    ("country", "postal_code"),
                    "email",
                    ("company", "vat_number"),
                    "note",
                    "link",
                    "ordered",
                ]
            },
        ),
        (
            "Answer",
            {
                "fields": [
                    ("delivery_price", "delivery_cost"),
                    ("min_days", "max_days"),
                    "return_cost",
                    "message",
                    "expires_on",
                    "answer",
                ]
            },
        ),
    ]
    inlines = [QuoteLineInline]

    @admin.display(description="The buyer's page")
    def link(self, quote: Quote) -> str:
        url = reverse("checkout:quote", args=[quote.token])
        return format_html('<a href="{}">{}</a>', url, url)

    @admin.display(description="Orders")
    def ordered(self, quote: Quote) -> str:
        return ", ".join(str(order) for order in quote.orders.all()) or "None"

    def save_model(
        self, request: HttpRequest, obj: Quote, form: ModelForm, change: bool
    ) -> None:
        """Store what was typed only while the request waits; the answer follows."""
        changed = [name for name in ANSWER_FIELDS if name in form.changed_data]
        if changed and obj.status == Quote.Status.REQUESTED:
            obj.save(update_fields=[*changed, "last_updated_at"])

    def save_formset(self, request, form: ModelForm, formset, change: bool) -> None:
        """Store the weights typed on the pieces and which piece is left out."""
        super().save_formset(request, form, formset, change)
        for row in formset.forms:
            weight = row.cleaned_data.get("weight_kg")
            if weight is not None and "weight_kg" in row.changed_data:
                set_variant_weight(
                    variant=row.instance.variant, weight_grams=round(weight * 1000)
                )

    def save_related(self, request, form: ModelForm, formsets, change: bool) -> None:
        """Send the answer once the pieces are saved, or say why it was not sent."""
        super().save_related(request, form, formsets, change)
        quote = form.instance
        answer = form.cleaned_data["answer"]
        message = form.cleaned_data["message"]
        try:
            if answer == SEND:
                prices = {name: form.cleaned_data[name] for name in PRICE_FIELDS}
                send_price(quote=quote, message=message, **prices)
                messages.success(request, "The price was emailed to the buyer.")
            elif answer == REFUSE:
                refuse_quote(quote=quote, message=message)
                messages.success(request, "The buyer was told by email.")
            elif form.changed_data and quote.status != Quote.Status.REQUESTED:
                messages.warning(
                    request, "Nothing was changed: choose an answer to send a price."
                )
        except BusinessError as exc:
            messages.error(request, f"Nothing was sent. {exc.messages[0]}")
