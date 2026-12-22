from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from common.models import TimestampedModel

ITEM_SKU_LENGTH = 64
ITEM_NAME_LENGTH = 255


class Supplier(TimestampedModel):
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    code = models.CharField(max_length=16, unique=True)
    email = models.EmailField(blank=True)
    country = models.CharField(max_length=2)
    priority = models.PositiveSmallIntegerField(default=100)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["priority", "name"]

    def __str__(self) -> str:
        return self.name


def feed_parser_choices() -> list[tuple[str, str]]:
    """Return the parser keys in SUPPLIER_FEED_PARSERS as field choices."""
    return [(key, key) for key in settings.SUPPLIER_FEED_PARSERS]


class SupplierFeed(TimestampedModel):
    supplier = models.ForeignKey(
        Supplier, on_delete=models.PROTECT, related_name="feeds"
    )
    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    parser = models.CharField(max_length=32, choices=feed_parser_choices)
    product_type = models.ForeignKey(
        "catalog.ProductType", on_delete=models.PROTECT, related_name="feeds"
    )
    sku_prefix = models.CharField(max_length=16, blank=True)
    price_multiplier = models.DecimalField(max_digits=6, decimal_places=3)
    priority = models.PositiveSmallIntegerField(default=100)

    class Meta:
        ordering = ["priority", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(price_multiplier__gt=0),
                name="suppliers_supplierfeed_price_multiplier_gt_0",
            )
        ]

    def __str__(self) -> str:
        return self.name


class SupplierFeedRun(TimestampedModel):
    class Status(models.TextChoices):
        RUNNING = "running"
        SUCCEEDED = "succeeded"
        FAILED = "failed"

    feed = models.ForeignKey(
        SupplierFeed, on_delete=models.CASCADE, related_name="runs"
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.RUNNING
    )
    source = models.CharField(max_length=255, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    unchanged_count = models.PositiveIntegerField(default=0)
    deactivated_count = models.PositiveIntegerField(default=0)
    invalid_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    price_warnings = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self) -> str:
        return f"{self.feed} {self.status}"


class SupplierStock(TimestampedModel):
    supplier = models.ForeignKey(
        Supplier, on_delete=models.PROTECT, related_name="stocks"
    )
    feed = models.ForeignKey(
        SupplierFeed,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stocks",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.CASCADE,
        related_name="supplier_stocks",
    )
    supplier_sku = models.CharField(max_length=64, blank=True)
    cost_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    quantity = models.PositiveIntegerField(default=0)
    feed_quantity = models.PositiveIntegerField(null=True, blank=True)
    feed_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    pieces_per_carton = models.PositiveIntegerField(null=True, blank=True)
    quantity_allocated = models.PositiveIntegerField(default=0)
    quantity_available = models.GeneratedField(
        expression=F("quantity") - F("quantity_allocated"),
        output_field=models.IntegerField(),
        db_persist=True,
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        indexes = [
            models.Index(fields=["variant", "is_active", "quantity_available"]),
            models.Index(fields=["supplier", "is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["supplier", "variant"],
                name="suppliers_supplierstock_unique_supplier_variant",
            ),
            models.UniqueConstraint(
                fields=["supplier", "supplier_sku"],
                condition=~Q(supplier_sku=""),
                name="suppliers_supplierstock_unique_supplier_sku",
            ),
            models.CheckConstraint(
                condition=Q(quantity_allocated__lte=F("quantity")),
                name="suppliers_supplierstock_allocated_lte_quantity",
            ),
            models.CheckConstraint(
                condition=Q(cost_price__isnull=True) | Q(cost_price__gte=0),
                name="suppliers_supplierstock_cost_price_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.supplier} / {self.variant}"


class SupplierItem(TimestampedModel):
    class Status(models.TextChoices):
        UNDECIDED = "undecided"
        ACCEPTED = "accepted"
        REJECTED = "rejected"

    supplier = models.ForeignKey(
        Supplier, on_delete=models.PROTECT, related_name="items"
    )
    feed = models.ForeignKey(
        SupplierFeed,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="items",
    )
    stock = models.OneToOneField(
        SupplierStock,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="item",
    )
    sku = models.CharField(max_length=ITEM_SKU_LENGTH)
    name = models.CharField(max_length=ITEM_NAME_LENGTH)
    cost_price = models.DecimalField(max_digits=12, decimal_places=2)
    quantity = models.PositiveIntegerField(default=0)
    weight_grams = models.PositiveIntegerField(null=True, blank=True)
    height_mm = models.PositiveIntegerField(null=True, blank=True)
    width_mm = models.PositiveIntegerField(null=True, blank=True)
    depth_mm = models.PositiveIntegerField(null=True, blank=True)
    pieces_per_carton = models.PositiveIntegerField(null=True, blank=True)
    image_urls = models.JSONField(default=list, blank=True)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.UNDECIDED
    )
    is_active = models.BooleanField(default=True)
    pushed_digest = models.CharField(
        max_length=64,
        blank=True,
        editable=False,
        help_text="Digest of what a push last carried for the item, to tell later "
        "edits apart.",
    )
    base_digest = models.CharField(
        max_length=64,
        blank=True,
        db_default="",
        editable=False,
        help_text="Digest of the other installation's copy this one started from; "
        "empty for an item that was never pulled or pushed.",
    )

    class Meta:
        ordering = ["sku"]
        indexes = [
            models.Index(fields=["status", "is_active"]),
            models.Index(fields=["feed", "is_active"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["supplier", "sku"],
                name="suppliers_supplieritem_unique_supplier_sku",
            ),
            models.CheckConstraint(
                condition=Q(cost_price__gte=0),
                name="suppliers_supplieritem_cost_price_gte_0",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.sku} {self.name}"


class StockMovement(models.Model):
    class Reason(models.TextChoices):
        IMPORT = "import"
        MANUAL = "manual"
        ALLOCATE = "allocate"
        DEALLOCATE = "deallocate"
        FULFILL = "fulfill"
        RETURN = "return"

    stock = models.ForeignKey(
        SupplierStock, on_delete=models.CASCADE, related_name="movements"
    )
    quantity_delta = models.IntegerField(default=0)
    allocated_delta = models.IntegerField(default=0)
    reason = models.CharField(max_length=20, choices=Reason.choices)
    reference = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["stock", "created_at"])]

    def __str__(self) -> str:
        return f"{self.stock_id} {self.reason} {self.quantity_delta:+}"
