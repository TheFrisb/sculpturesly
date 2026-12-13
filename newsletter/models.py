from django.db import models

from common.models import TimestampedModel


class Subscriber(TimestampedModel):
    email = models.EmailField(unique=True)
    token = models.CharField(max_length=64, unique=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return self.email


class StockAlert(TimestampedModel):
    email = models.EmailField()
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.CASCADE,
        related_name="stock_alerts",
    )
    token = models.CharField(max_length=64, unique=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["email", "variant"],
                name="newsletter_stockalert_one_per_email_variant",
            )
        ]

    def __str__(self) -> str:
        return f"{self.email} -> {self.variant_id}"
