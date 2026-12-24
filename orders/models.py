from __future__ import annotations

import uuid
from typing import Any

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from common.models import TimestampedModel


class Order(TimestampedModel):
    class Status(models.TextChoices):
        UNCONFIRMED = "unconfirmed"
        UNFULFILLED = "unfulfilled"
        PARTIALLY_FULFILLED = "partially_fulfilled"
        FULFILLED = "fulfilled"
        CANCELED = "canceled"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid"
        PARTIALLY_PAID = "partially_paid"
        PAID = "paid"
        PARTIALLY_REFUNDED = "partially_refunded"
        REFUNDED = "refunded"

    class CancelReason(models.TextChoices):
        UNPAID = "unpaid", "Not paid in time"
        REOPENED = "reopened", "Customer returned to checkout"

    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="orders",
    )
    email = models.EmailField()
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.UNCONFIRMED
    )
    payment_status = models.CharField(
        max_length=20, choices=PaymentStatus.choices, default=PaymentStatus.UNPAID
    )
    currency = models.CharField(max_length=3, default=settings.STORE_CURRENCY)
    shipping_address = models.ForeignKey(
        "accounts.Address",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    billing_address = models.ForeignKey(
        "accounts.Address",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    shipping_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_code = models.CharField(max_length=64, blank=True)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    customer_note = models.TextField(blank=True)
    cancel_reason = models.CharField(
        max_length=16, choices=CancelReason.choices, blank=True, db_default=""
    )
    cart_restored_at = models.DateTimeField(null=True, blank=True)
    quote = models.ForeignKey(
        "quotes.Quote",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="orders",
    )
    lines: models.Manager[Any]

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["user", "created_at"]),
            models.Index(fields=["email"]),
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["payment_status"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(shipping_price__gte=0),
                name="orders_order_shipping_price_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(subtotal__gte=0), name="orders_order_subtotal_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(discount_amount__gte=0),
                name="orders_order_discount_amount_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(tax_amount__gte=0), name="orders_order_tax_amount_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(total__gte=0), name="orders_order_total_gte_0"
            ),
        ]

    def __str__(self) -> str:
        return f"#{self.pk}"


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="order_lines",
    )
    product_name = models.CharField(max_length=255)
    variant_name = models.CharField(max_length=255, blank=True)
    sku = models.CharField(max_length=64)
    quantity = models.PositiveIntegerField()
    quantity_fulfilled = models.PositiveIntegerField(default=0)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    total_price = models.GeneratedField(
        expression=F("quantity") * F("unit_price"),
        output_field=models.DecimalField(max_digits=12, decimal_places=2),
        db_persist=True,
    )
    is_shipping_required = models.BooleanField(default=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "variant"],
                condition=Q(variant__isnull=False),
                name="orders_orderline_unique_variant_per_order",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1), name="orders_orderline_quantity_gte_1"
            ),
            models.CheckConstraint(
                condition=Q(quantity_fulfilled__lte=F("quantity")),
                name="orders_orderline_fulfilled_lte_quantity",
            ),
            models.CheckConstraint(
                condition=Q(unit_price__gte=0),
                name="orders_orderline_unit_price_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.sku} x{self.quantity}"


class Fulfillment(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        SHIPPED = "shipped"
        DELIVERED = "delivered"
        CANCELED = "canceled"
        RETURNED = "returned"

    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="fulfillments"
    )
    supplier = models.ForeignKey(
        "suppliers.Supplier", on_delete=models.PROTECT, related_name="fulfillments"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    shipping_method = models.ForeignKey(
        "shipping.ShippingMethod",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="fulfillments",
    )
    shipping_method_name = models.CharField(max_length=255, blank=True)
    shipping_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shipping_cost_price = models.DecimalField(
        max_digits=12, decimal_places=2, default=0
    )
    package_count = models.PositiveSmallIntegerField(default=1)
    agreed_min_days = models.PositiveSmallIntegerField(null=True, blank=True)
    agreed_max_days = models.PositiveSmallIntegerField(null=True, blank=True)
    supplier_reference = models.CharField(max_length=128, blank=True)
    carrier = models.CharField(max_length=64, blank=True)
    tracking_number = models.CharField(max_length=128, blank=True)
    tracking_url = models.URLField(max_length=2048, blank=True)
    shipped_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["pk"]
        indexes = [models.Index(fields=["supplier", "status"])]
        constraints = [
            models.CheckConstraint(
                condition=Q(shipping_price__gte=0),
                name="orders_fulfillment_shipping_price_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(shipping_cost_price__gte=0),
                name="orders_fulfillment_shipping_cost_price_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(package_count__gte=1),
                name="orders_fulfillment_package_count_gte_1",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.order_id}-{self.pk}"


class FulfillmentLine(models.Model):
    fulfillment = models.ForeignKey(
        Fulfillment, on_delete=models.CASCADE, related_name="lines"
    )
    order_line = models.ForeignKey(
        OrderLine, on_delete=models.CASCADE, related_name="fulfillment_lines"
    )
    stock = models.ForeignKey(
        "suppliers.SupplierStock",
        on_delete=models.PROTECT,
        related_name="fulfillment_lines",
    )
    quantity = models.PositiveIntegerField()
    unit_cost_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )

    class Meta:
        indexes = [models.Index(fields=["stock", "fulfillment"])]
        constraints = [
            models.UniqueConstraint(
                fields=["fulfillment", "order_line"],
                name="orders_fulfillmentline_unique_line",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1),
                name="orders_fulfillmentline_quantity_gte_1",
            ),
            models.CheckConstraint(
                condition=Q(unit_cost_price__isnull=True) | Q(unit_cost_price__gte=0),
                name="orders_fulfillmentline_unit_cost_price_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.order_line_id} x{self.quantity}"


class OrderEvent(models.Model):
    class Kind(models.TextChoices):
        PLACED = "placed"
        PAID = "paid"
        CANCELED = "canceled"
        REFUNDED = "refunded"
        DISPUTED = "disputed"
        FULFILLMENT_CREATED = "fulfillment_created"
        FULFILLMENT_SHIPPED = "fulfillment_shipped"
        FULFILLMENT_DELIVERED = "fulfillment_delivered"
        FULFILLMENT_CANCELED = "fulfillment_canceled"
        EMAIL_SENT = "email_sent"
        NOTE = "note"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=32, choices=Kind.choices)
    message = models.TextField(blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [models.Index(fields=["order", "created_at"])]

    def __str__(self) -> str:
        return f"{self.order_id} {self.kind}"
