import hashlib
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.apps import apps
from django.db import models
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import Q, QuerySet

from catalog.models import Product
from suppliers.models import SupplierItem

Status = SupplierItem.Status
CONTENT_MODELS = (
    "catalog.Category",
    "catalog.Attribute",
    "catalog.AttributeValue",
    "catalog.ProductType",
    "catalog.ProductTypeAttribute",
    "catalog.Product",
    "catalog.ProductAttributeValue",
    "catalog.ProductVariant",
    "catalog.VariantAttributeValue",
    "catalog.Collection",
    "catalog.CollectionProduct",
    "catalog.ProductImage",
    "catalog.SlugRedirect",
    "content.Hero",
    "content.Spotlight",
    "content.SelectedPiece",
    "content.Room",
    "content.Story",
    "content.Craft",
    "content.CraftStep",
    "content.PopularSearch",
    "content.Topic",
    "content.Post",
    "content.PostSection",
    "shipping.ShippingMethod",
    "shipping.ShippingRate",
    "suppliers.Supplier",
    "suppliers.SupplierFeed",
    "suppliers.SupplierFeedRun",
    "suppliers.SupplierStock",
    "suppliers.SupplierItem",
)


@dataclass(frozen=True, slots=True)
class ChangedItem:
    """A supplier item whose bundle is not the one a push or pull last carried."""

    item: SupplierItem
    bundle: dict[str, Any]
    digest: str


def get_content_models() -> list[type[models.Model]]:
    """Return the models whose rows a pull copies whole.

    Every other table reaches a development machine empty, so a model with data
    about customers, orders or accounts must never be listed in CONTENT_MODELS.
    """
    return [apps.get_model(label) for label in CONTENT_MODELS]


def get_content_tables() -> list[str]:
    """Return the tables a pull copies whole.

    They are the tables of get_content_models, those of their many-to-many
    fields that have no model of their own, and Django's list of migrations.
    """
    tables = [MigrationRecorder.Migration._meta.db_table]
    for model in get_content_models():
        tables.append(model._meta.db_table)
        links = [field.remote_field.through for field in model._meta.local_many_to_many]
        tables.extend(
            link._meta.db_table for link in links if link and link._meta.auto_created
        )
    return tables


def get_edit_counts(*, since: datetime) -> dict[str, int]:
    """Return how many rows of each content model were saved after since.

    Models without a last_updated_at are left out, and so are models without
    such rows.

    Args:
        since: When the last pull finished.
    """
    counts = {}
    for model in get_content_models():
        if any(field.name == "last_updated_at" for field in model._meta.fields):
            count = model._default_manager.filter(last_updated_at__gt=since).count()
            if count:
                counts[str(model._meta.verbose_name_plural)] = count
    return counts


def get_pushable_items(
    *, skus: Sequence[str] = (), unwritten: bool = False
) -> QuerySet[SupplierItem]:
    """Return the decided items a push considers, oldest first.

    Args:
        skus: Only the items with these supplier SKUs, described or not.
        unwritten: Also accepted items whose product has no description yet.
    """
    items = get_bundle_items().order_by("pk")
    rejected = Q(status=Status.REJECTED, stock__isnull=True)
    accepted = Q(status=Status.ACCEPTED, stock__isnull=False)
    if skus:
        return items.filter(rejected | accepted, sku__in=skus)
    if not unwritten:
        accepted &= ~Q(stock__variant__product__description="")
    return items.filter(rejected | accepted)


def get_undecided_again_items() -> QuerySet[SupplierItem]:
    """Return undecided items that a push or pull carried before, oldest first.

    A push sends decisions only, so one that was taken back here never reaches
    the other installation.
    """
    return (
        get_bundle_items()
        .filter(status=Status.UNDECIDED)
        .exclude(pushed_digest="")
        .order_by("pk")
    )


def iter_changed_items(
    *, items: QuerySet[SupplierItem], unchanged: bool = False
) -> Iterator[ChangedItem]:
    """Yield the items that changed since a push or pull last carried them.

    Args:
        items: Items from get_bundle_items or a function built on it.
        unchanged: Also yield the items that did not change.
    """
    for item in items.iterator(chunk_size=500):
        bundle = get_item_bundle(item=item)
        digest = get_bundle_digest(bundle=bundle)
        if unchanged or digest != item.pushed_digest:
            yield ChangedItem(item=item, bundle=bundle, digest=digest)


def get_bundle_items() -> QuerySet[SupplierItem]:
    """Return supplier items with everything get_item_bundle reads already loaded."""
    return SupplierItem.objects.select_related(
        "supplier", "stock__variant__product__category"
    ).prefetch_related(
        "stock__variant__product__images",
        "stock__variant__product__attribute_values__attribute",
    )


def get_item_bundle(*, item: SupplierItem) -> dict[str, Any]:
    """Return what a push carries for an item: its decision and its product's copy.

    Rows are named by code, slug and file name only, never by id, so the bundle
    reads the same on another installation.

    Args:
        item: Item from get_bundle_items.

    Returns:
        JSON-ready data; product is None while the item has no stock.
    """
    stock = item.stock
    return {
        "supplier": item.supplier.code,
        "sku": item.sku,
        "status": item.status,
        "product": (
            None if stock is None else _product_bundle(product=stock.variant.product)
        ),
    }


def get_bundle_digest(*, bundle: dict[str, Any]) -> str:
    """Return the SHA-256 hex digest of a bundle; equal content gives equal digests.

    Args:
        bundle: Data from get_item_bundle.
    """
    text = json.dumps(bundle, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _product_bundle(*, product: Product) -> dict[str, Any]:
    """Return a product's copy, attribute values and photos, in a fixed order."""
    images = sorted(
        product.images.all(),
        key=lambda image: (image.sortable_order, image.image.name),
    )
    return {
        "name": product.name,
        "description": product.description,
        "long_description": product.long_description,
        "writer": product.writer,
        "category": product.category.slug if product.category else None,
        "values": sorted(
            [value.attribute.slug, value.slug, value.name]
            for value in product.attribute_values.all()
        ),
        "images": [
            {
                "name": image.image.name,
                "sortable_order": image.sortable_order,
                "alt": image.alt,
                "is_styled": image.is_styled,
                "source_url": image.source_url,
                "upscaler": image.upscaler,
            }
            for image in images
        ],
    }
