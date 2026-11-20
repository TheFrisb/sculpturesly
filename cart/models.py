from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q

from common.models import TimestampedModel


class Cart(TimestampedModel):
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="carts",
    )
    email = models.EmailField(blank=True)
    shipping_address = models.ForeignKey(
        "accounts.Address",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    billing_address = models.ForeignKey(
        "accounts.Address",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    discount_code = models.CharField(max_length=64, blank=True)
    customer_note = models.TextField(blank=True)

    class Meta:
        indexes = [models.Index(fields=["last_updated_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(user__isnull=False),
                name="cart_cart_one_per_user",
            )
        ]

    def __str__(self) -> str:
        return str(self.token)


class CartLine(TimestampedModel):
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, related_name="lines")
    variant = models.ForeignKey(
        "catalog.ProductVariant", on_delete=models.CASCADE, related_name="+"
    )
    quantity = models.PositiveIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["cart", "variant"], name="cart_cartline_unique_variant"
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1), name="cart_cartline_quantity_gte_1"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.variant_id} x{self.quantity}"
