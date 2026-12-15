from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

from common.models import TimestampedModel


class Voucher(TimestampedModel):
    class Kind(models.TextChoices):
        PERCENT = "percent"
        FIXED = "fixed"

    code = models.CharField(max_length=64, unique=True)
    kind = models.CharField(max_length=10, choices=Kind.choices)
    value = models.DecimalField(max_digits=12, decimal_places=2)
    min_subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    usage_limit = models.PositiveIntegerField(null=True, blank=True)
    usage_limit_per_user = models.PositiveSmallIntegerField(null=True, blank=True)
    email = models.EmailField(
        blank=True,
        db_default="",
        help_text="Only orders placed with this address may use it; empty for anyone.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(
                Lower("code"), name="discounts_voucher_unique_code_lower"
            ),
            models.CheckConstraint(
                condition=Q(value__gt=0), name="discounts_voucher_value_gt_0"
            ),
            models.CheckConstraint(
                condition=~Q(kind="percent") | Q(value__lte=100),
                name="discounts_voucher_percent_lte_100",
            ),
            models.CheckConstraint(
                condition=Q(min_subtotal__gte=0),
                name="discounts_voucher_min_subtotal_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(starts_at__isnull=True)
                | Q(ends_at__isnull=True)
                | Q(ends_at__gt=F("starts_at")),
                name="discounts_voucher_ends_after_starts",
            ),
        ]

    def __str__(self) -> str:
        return self.code


class VoucherUse(models.Model):
    voucher = models.ForeignKey(Voucher, on_delete=models.CASCADE, related_name="uses")
    order = models.ForeignKey(
        "orders.Order", on_delete=models.CASCADE, related_name="voucher_uses"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="voucher_uses",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["voucher", "user"])]
        constraints = [
            models.UniqueConstraint(
                fields=["order"], name="discounts_voucheruse_one_per_order"
            )
        ]

    def __str__(self) -> str:
        return f"{self.voucher_id} -> {self.order_id}"
