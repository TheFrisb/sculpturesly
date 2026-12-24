from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from common.models import TimestampedModel


class Quote(TimestampedModel):
    class Status(models.TextChoices):
        REQUESTED = "requested", "Waits for a price"
        PRICED = "priced", "Price sent"
        REFUSED = "refused", "Cannot be delivered"
        CLOSED = "closed", "Closed by the buyer"

    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="quotes",
    )
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.REQUESTED
    )
    email = models.EmailField()
    country = models.CharField(max_length=2)
    postal_code = models.CharField(max_length=20)
    company = models.CharField(max_length=255, blank=True)
    vat_number = models.CharField("VAT number", max_length=20, blank=True)
    note = models.TextField(blank=True)
    due_on = models.DateField("price promised for")
    delay_count = models.PositiveSmallIntegerField(default=0)
    store_reminded_at = models.DateTimeField(null=True, blank=True)
    delivery_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    delivery_cost = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    min_days = models.PositiveSmallIntegerField(null=True, blank=True)
    max_days = models.PositiveSmallIntegerField(null=True, blank=True)
    return_cost = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    message = models.TextField(blank=True)
    expires_on = models.DateField("last day", null=True, blank=True)
    buyer_reminded_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    cart = models.OneToOneField(
        "cart.Cart", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    lines: models.Manager[Any]
    orders: models.Manager[Any]

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["status", "due_on"]),
            models.Index(fields=["status", "expires_on"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="priced")
                | Q(
                    delivery_price__isnull=False,
                    min_days__isnull=False,
                    max_days__isnull=False,
                    expires_on__isnull=False,
                ),
                name="quotes_quote_priced_is_complete",
            ),
            models.CheckConstraint(
                condition=Q(min_days__isnull=True) | Q(min_days__lte=F("max_days")),
                name="quotes_quote_days_in_order",
            ),
            models.CheckConstraint(
                condition=Q(delivery_price__isnull=True) | Q(delivery_price__gte=0),
                name="quotes_quote_delivery_price_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"Q{self.pk}"


class QuoteLine(models.Model):
    quote = models.ForeignKey(Quote, on_delete=models.CASCADE, related_name="lines")
    variant = models.ForeignKey(
        "catalog.ProductVariant", on_delete=models.CASCADE, related_name="+"
    )
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    is_left_out = models.BooleanField(
        "cannot be delivered",
        default=False,
        help_text="The quote covers the other pieces and names this one as left out.",
    )

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["quote", "variant"], name="quotes_quoteline_unique_variant"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1), name="quotes_quoteline_quantity_gte_1"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.variant} x{self.quantity}"
