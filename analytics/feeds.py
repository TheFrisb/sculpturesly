from collections import Counter
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db.models import Prefetch
from django.urls import reverse

from catalog.models import AttributeValue, Category, ProductImage, ProductVariant
from catalog.selectors import MATERIAL_SLUG, get_category_path, get_product_title
from common.seo import SITE_NAME, absolute_url
from shipping.selectors import (
    DeliveryDestination,
    list_delivery_destinations,
    list_rate_weight_limits,
)
from suppliers.selectors import get_available_quantities

FEED_FIELDS = (
    "id",
    "title",
    "description",
    "availability",
    "condition",
    "price",
    "link",
    "image_link",
    "additional_image_link",
    "brand",
    "item_group_id",
    "product_type",
)
ID_FIELDS = {"meta": "id", "tiktok": "sku_id", "google": "id", "pinterest": "id"}
EXTRA_FIELDS = {
    "google": ("identifier_exists", "adult", "shipping_weight"),
    "pinterest": ("adult",),
}
GOOGLE = "google"
PINTEREST = "pinterest"
ADULT_VALUES = {GOOGLE: ("yes", "no"), PINTEREST: ("true", "false")}
SHIPPING_FIELD = "shipping(country:price:min_transit_time:max_transit_time)"
PHOTO_RENDITION = "picture_jpeg_1200"
DESCRIPTION_LENGTH = 5000
EXTRA_IMAGES = 10


def list_feed_rows() -> list[dict[str, Any]]:
    """Return the platform-independent feed rows, one per variant.

    Includes every variant of a published product that has a photo and is not
    freight-only; sold-out variants are listed as out of stock. The id is the SKU, which
    the pixels and server events also report.

    Returns:
        Rows with the keys of FEED_FIELDS and EXTRA_FIELDS, default variants first
        within a product. shipping maps each country to a value for Google's shipping
        column, and adult is a bool. item_group_id is empty unless the product has
        several variants that are not freight-only, with or without a photo.
    """
    variants = list(
        ProductVariant.objects.filter(product__is_published=True, is_freight_only=False)
        .select_related("product__product_type", "product__category")
        .prefetch_related(
            "product__images__variants",
            Prefetch(
                "product__attribute_values",
                queryset=AttributeValue.objects.filter(attribute__slug=MATERIAL_SLUG),
                to_attr="materials",
            ),
        )
        .order_by("product_id", "-is_default", "pk")
    )
    quantities = get_available_quantities(variants=variants)
    siblings = Counter(variant.product_id for variant in variants)
    paths: dict[int, list[Category]] = {}
    limits = list_rate_weight_limits()
    destinations: dict[int | None, list[DeliveryDestination]] = {}
    rows = []
    for variant in variants:
        product = variant.product
        photos = _photos(variant=variant)
        if not photos:
            continue
        quantity = quantities[variant.pk]
        is_grouped = siblings[variant.product_id] > 1
        link = reverse("shop:product", args=[product.slug])
        if not variant.is_default:
            link += f"?variant={variant.pk}"
        if product.category_id is not None and product.category_id not in paths:
            paths[product.category_id] = [
                step
                for step in get_category_path(category=product.category)
                if step.is_active
            ]
        path = paths.get(product.category_id, [])
        title = get_product_title(
            name=product.name, materials=product.materials, path=path
        )
        text = product.long_description or product.description or product.name
        weight = variant.weight_grams or 0
        band = next((limit for limit in limits if limit >= weight), None)
        if band not in destinations:
            destinations[band] = list_delivery_destinations(weight_grams=weight)
        rows.append(
            {
                "id": variant.sku,
                "title": (
                    f"{title} · {variant.name}"
                    if is_grouped and variant.name
                    else title
                ),
                "description": " ".join(text.split())[:DESCRIPTION_LENGTH],
                "availability": (
                    "in stock" if quantity is None or quantity > 0 else "out of stock"
                ),
                "condition": "new",
                "price": f"{variant.price} {settings.STORE_CURRENCY}",
                "link": absolute_url(link),
                "image_link": photos[0],
                "additional_image_link": ",".join(photos[1 : EXTRA_IMAGES + 1]),
                "brand": SITE_NAME,
                "item_group_id": product.slug if is_grouped else "",
                "product_type": " > ".join(step.name for step in path),
                "identifier_exists": "no",
                "adult": product.is_adult,
                "shipping_weight": f"{weight / 1000:g} kg",
                "shipping": {
                    place.country: _shipping(
                        place=place, is_free=product.has_free_shipping
                    )
                    for place in destinations[band]
                },
            }
        )
    return rows


def build_feed(*, platform: str) -> tuple[list[str], list[list[str]]]:
    """Return one platform's catalog feed as a header and rows of cells.

    Columns are FEED_FIELDS, with the platform's own id column name, and its
    EXTRA_FIELDS. Google's feed writes availability with underscores and adds one
    shipping column per delivery country, empty where no rate covers the weight.
    Adult products are only in the feeds that flag them, Google's and Pinterest's.

    Args:
        platform: A key of ID_FIELDS.

    Raises:
        KeyError: when platform is not a key of ID_FIELDS.
    """
    id_field = ID_FIELDS[platform]
    extra = EXTRA_FIELDS.get(platform, ())
    rows = list_feed_rows()
    countries = (
        sorted({country for row in rows for country in row["shipping"]})
        if platform == GOOGLE
        else []
    )
    header = [id_field, *FEED_FIELDS[1:], *extra, *[SHIPPING_FIELD] * len(countries)]
    table = []
    for row in rows:
        if row["adult"] and platform not in ADULT_VALUES:
            continue
        cells = {**row}
        if platform == GOOGLE:
            cells["availability"] = row["availability"].replace(" ", "_")
        if platform in ADULT_VALUES:
            yes, no = ADULT_VALUES[platform]
            cells["adult"] = yes if row["adult"] else no
        table.append(
            [
                *(cells[field] for field in (*FEED_FIELDS, *extra)),
                *(row["shipping"].get(country, "") for country in countries),
            ]
        )
    return header, table


def _shipping(*, place: DeliveryDestination, is_free: bool) -> str:
    """Return a country's delivery in the format of Google's shipping column."""
    price = Decimal(0) if is_free else place.price
    return ":".join(
        [
            place.country,
            f"{price:.2f} {settings.STORE_CURRENCY}",
            str(place.min_delivery_days),
            str(place.max_delivery_days),
        ]
    )


def _photos(*, variant: ProductVariant) -> list[str]:
    """Return the photo URLs of a variant, only the styled ones when any exist.

    Requires product__images__variants to be prefetched.
    """
    images: list[ProductImage] = [
        image
        for image in variant.product.images.all()
        if not image.variants.all() or variant in image.variants.all()
    ]
    shown = [image for image in images if image.is_styled] or images
    return [absolute_url(getattr(image, PHOTO_RENDITION).url) for image in shown]
