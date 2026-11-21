import hashlib
import json
from typing import Any

from django.db.models import QuerySet

from catalog.models import Product
from suppliers.models import SupplierItem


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
