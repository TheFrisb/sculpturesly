from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.fields.json import KT

from common.models import TimestampedModel


class Customer(TimestampedModel):
    provider = models.CharField(max_length=32)
    provider_reference = models.CharField(max_length=255, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="payment_customers",
    )
    email = models.EmailField()

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "provider_reference"],
                condition=~Q(provider_reference=""),
                name="payments_customer_unique_provider_reference",
            ),
            models.UniqueConstraint(
                fields=["provider", "user"],
                condition=Q(user__isnull=False),
                name="payments_customer_one_per_user",
            ),
            models.UniqueConstraint(
                fields=["provider", "email"],
                condition=Q(user__isnull=True),
                name="payments_customer_one_guest_per_email",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.provider} {self.email}"


class WebhookEvent(models.Model):
    provider = models.CharField(max_length=32)
    event_id = models.CharField(max_length=255)
    event_type = models.CharField(max_length=128, blank=True)
    payload = models.JSONField(default=dict)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-received_at", "-pk"]
        indexes = [models.Index(fields=["provider", "processed_at"])]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "event_id"],
                name="payments_webhookevent_unique_provider_event",
            )
        ]

    def __str__(self) -> str:
        return f"{self.provider}:{self.event_id}"


class Payment(TimestampedModel):
    class Status(models.TextChoices):
        PENDING = "pending"
        PROCESSING = "processing"
        PAID = "paid"
        PARTIALLY_PAID = "partially_paid"
        FAILED = "failed"
        EXPIRED = "expired"
        CANCELED = "canceled"
        REFUNDED = "refunded"
        PARTIALLY_REFUNDED = "partially_refunded"

    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="payments"
    )
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    provider = models.CharField(max_length=32)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    currency = models.CharField(max_length=3)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    refunded_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    provider_reference = models.CharField(max_length=255, blank=True)
    provider_data = models.JSONField(default=dict, blank=True)
    checkout_url = models.URLField(max_length=2048, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [
            models.Index(fields=["order", "status"]),
            models.Index(fields=["provider", "status"]),
            models.Index(fields=["expires_at"]),
            models.Index(
                KT("provider_data__payment_intent"),
                name="payments_payment_intent",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "provider_reference"],
                condition=~Q(provider_reference=""),
                name="payments_payment_unique_provider_reference",
            ),
            models.CheckConstraint(
                condition=Q(amount__gte=0), name="payments_payment_amount_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(paid_amount__gte=0),
                name="payments_payment_paid_amount_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(refunded_amount__gte=0)
                & Q(refunded_amount__lte=F("paid_amount")),
                name="payments_payment_refunded_lte_paid",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.provider} {self.token}"


class PaymentEvent(models.Model):
    class Kind(models.TextChoices):
        CREATED = "created"
        PROCESSING = "processing"
        PAID = "paid"
        PARTIALLY_PAID = "partially_paid"
        FAILED = "failed"
        EXPIRED = "expired"
        CANCELED = "canceled"
        REFUNDED = "refunded"
        DISPUTED = "disputed"
        NOTE = "note"

    payment = models.ForeignKey(
        Payment, on_delete=models.CASCADE, related_name="events"
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    provider_reference = models.CharField(max_length=255, blank=True)
    message = models.TextField(blank=True)
    webhook = models.ForeignKey(
        WebhookEvent,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="payment_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "pk"]
        indexes = [
            models.Index(fields=["payment", "created_at"]),
            models.Index(fields=["kind", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.payment_id} {self.kind}"
