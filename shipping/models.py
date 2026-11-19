from __future__ import annotations

from django.db import models
from django.db.models import F, Q

from common.models import TimestampedModel


class ShippingMethod(TimestampedModel):
    supplier = models.ForeignKey(
        "suppliers.Supplier",
        on_delete=models.PROTECT,
        related_name="shipping_methods",
    )
    name = models.CharField(max_length=255)
    carrier = models.CharField(max_length=64, blank=True)
    max_items_per_package = models.PositiveSmallIntegerField(
        default=3,
        help_text=(
            "Pieces that travel in one package. A larger shipment is split, and "
            "each package pays the rate of its own weight: with 3, pieces 1 to 3 "
            "pay once, 4 to 6 twice, 7 to 9 three times."
        ),
    )
    max_packages = models.PositiveSmallIntegerField(
        default=3,
        help_text=(
            "Packages one shipment may hold. An order that needs more cannot be "
            "delivered with this method."
        ),
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["supplier", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["supplier", "name"],
                name="shipping_shippingmethod_unique_name_per_supplier",
            ),
            models.CheckConstraint(
                condition=Q(max_items_per_package__gte=1),
                name="shipping_shippingmethod_items_per_package_gte_1",
            ),
            models.CheckConstraint(
                condition=Q(max_packages__gte=1),
                name="shipping_shippingmethod_max_packages_gte_1",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.supplier} / {self.name}"


class ShippingRate(models.Model):
    method = models.ForeignKey(
        ShippingMethod, on_delete=models.CASCADE, related_name="rates"
    )
    country = models.CharField(max_length=2)
    min_weight_grams = models.PositiveIntegerField(default=0)
    max_weight_grams = models.PositiveIntegerField()
    cost_price = models.DecimalField(max_digits=12, decimal_places=2)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    min_delivery_days = models.PositiveSmallIntegerField()
    max_delivery_days = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["country", "min_weight_grams"]
        indexes = [models.Index(fields=["method", "country"])]
        constraints = [
            models.UniqueConstraint(
                fields=["method", "country", "min_weight_grams"],
                name="shipping_shippingrate_unique_band",
            ),
            models.CheckConstraint(
                condition=Q(min_weight_grams__lt=F("max_weight_grams")),
                name="shipping_shippingrate_weight_band_valid",
            ),
            models.CheckConstraint(
                condition=Q(min_delivery_days__lte=F("max_delivery_days")),
                name="shipping_shippingrate_delivery_days_valid",
            ),
            models.CheckConstraint(
                condition=Q(price__gte=0), name="shipping_shippingrate_price_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(cost_price__gte=0),
                name="shipping_shippingrate_cost_price_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.country} {self.min_weight_grams}-{self.max_weight_grams}g"
