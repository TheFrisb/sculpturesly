import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db.models import Prefetch, Q
from django.urls import reverse
from django.utils.text import capfirst

from analytics.conversions import META, PINTEREST, TIKTOK
from catalog.models import AttributeValue, Category, ProductImage, ProductVariant
from catalog.selectors import (
    COLOUR_SLUG,
    get_active_category_path,
    get_exact_names,
    get_gallery,
    get_product_title,
    list_title_parts,
    pick_telling_parts,
    prefetch_materials,
)
from common.seo import SITE_NAME, absolute_url
from common.templatetags.formats import without_article
from shipping.selectors import (
    HANDLING_DAYS,
    DeliveryDestination,
    list_delivery_destinations,
    list_rate_weight_limits,
)
from suppliers.selectors import get_available_quantities, is_sellable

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
GOOGLE = "google"
BING = "bing"
PLATFORMS = (META, TIKTOK, GOOGLE, PINTEREST, BING)
COLUMN_NAMES = {
    TIKTOK: {"id": "sku_id"},
    GOOGLE: {"title": "structured_title", "description": "structured_description"},
}
SHIPPING_FIELD = "shipping(country:price:min_transit_time:max_transit_time)"
SHIPPING_PRICES_FIELD = "shipping(country:price)"
EXTRA_FIELDS = {
    META: ("identifier_exists", "color", "material"),
    GOOGLE: (
        "identifier_exists",
        "adult",
        "shipping_weight",
        "color",
        "material",
        "product_height",
        "product_width",
        "product_length",
        "product_weight",
        "min_handling_time",
        "max_handling_time",
    ),
    PINTEREST: ("adult", "color", "material"),
    BING: ("color", "material", SHIPPING_PRICES_FIELD, "identifier_exists"),
}
ADULT_VALUES = {GOOGLE: ("yes", "no"), PINTEREST: ("true", "false")}
WITHOUT_NUDES = (GOOGLE, PINTEREST, BING)
WITHOUT_BRAND = (META, GOOGLE, BING)
ONE_COLOUR = (META, PINTEREST)
AI_SOURCE = "trained_algorithmic_media"
OTHER_SOURCE = "default"
SUBJECT_SLUG = "subject"
NUDES_SLUG = "nudes"
MULTICOLOURED_SLUG = "multicoloured"
MOST_NAMES = 3
LEAST_SIDE_MM = 10
TITLE_LENGTH = 150
PHOTO_RENDITION = "picture_jpeg_1200"
DESCRIPTION_LENGTH = 5000
EXTRA_IMAGES = 10


def list_feed_rows() -> list[dict[str, Any]]:
    """Return the platform-independent feed rows, one per variant.

    Includes every variant of a published product that has a photo and is not
    freight-only; sold-out variants are listed as out of stock. A product that
    is_out_of_collections is left out, as the shop promotes it nowhere. The id is the
    SKU, which the pixels and server events also report. Rows that would share a title
    add their height, width and colour, in that order, as far as it tells them apart.

    Returns:
        Rows with the keys of FEED_FIELDS and EXTRA_FIELDS, default variants first
        within a product. shipping maps each country to a value for Google's shipping
        column, and adult is a bool, as are is_nude and is_ai_written, which says that
        a language model wrote the title and description. color holds up to MOST_NAMES
        colours and main_color those of the first colour value. item_group_id is empty
        unless the product has several variants that are not freight-only, with or
        without a photo.
    """
    variants = list(
        ProductVariant.objects.filter(
            product__is_published=True,
            product__is_out_of_collections=False,
            is_freight_only=False,
        )
        .select_related("product__product_type", "product__category")
        .prefetch_related(
            "product__images__variants",
            prefetch_materials("product__"),
            Prefetch(
                "product__attribute_values",
                queryset=AttributeValue.objects.filter(
                    Q(attribute__slug=COLOUR_SLUG)
                    | Q(attribute__slug=SUBJECT_SLUG, slug=NUDES_SLUG)
                ).select_related("attribute"),
                to_attr="feed_values",
            ),
        )
        .order_by("product_id", "-is_default", "pk")
    )
    quantities = get_available_quantities(variants=variants)
    siblings = Counter(variant.product_id for variant in variants)
    paths: dict[int, list[Category]] = {}
    limits = list_rate_weight_limits()
    destinations: dict[int | None, list[DeliveryDestination]] = {}
    rows: list[dict[str, Any]] = []
    parts = []
    for variant in variants:
        product = variant.product
        photos = _photos(variant=variant)
        if not photos:
            continue
        is_grouped = siblings[variant.product_id] > 1
        link = reverse("shop:product", args=[product.slug])
        if not variant.is_default:
            link += f"?variant={variant.pk}"
        if product.category_id is not None and product.category_id not in paths:
            paths[product.category_id] = get_active_category_path(
                category=product.category
            )
        path = paths.get(product.category_id, [])
        materials = product.materials
        title = get_product_title(
            name=without_article(product.name), materials=materials, path=path
        )
        texts = (product.description, product.long_description)
        text = " ".join(filter(None, texts)) or product.name
        values = getattr(product, "feed_values", [])
        colours = [value for value in values if value.attribute.slug == COLOUR_SLUG]
        parts.append(list_title_parts(variant=variant, colours=colours))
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
                    "in stock"
                    if is_sellable(quantities[variant.pk])
                    else "out of stock"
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
                "is_nude": len(colours) < len(values),
                "is_ai_written": bool(product.writer),
                "color": _colour_names(values=colours),
                "main_color": _colour_names(values=colours[:1]),
                "material": "/".join(get_exact_names(values=materials)[:MOST_NAMES]),
                "shipping_weight": f"{weight / 1000:g} kg",
                "product_height": _side(variant.height_mm),
                "product_width": _side(variant.width_mm),
                "product_length": _side(variant.depth_mm),
                "product_weight": f"{weight / 1000:g} kg" if weight else "",
                "min_handling_time": str(HANDLING_DAYS[0]),
                "max_handling_time": str(HANDLING_DAYS[1]),
                "shipping": {
                    place.country: _shipping(
                        place=place, is_free=product.has_free_shipping
                    )
                    for place in destinations[band]
                },
                SHIPPING_PRICES_FIELD: ",".join(
                    _shipping_price(place=place, is_free=product.has_free_shipping)
                    for place in destinations[band]
                ),
            }
        )
    titles = _distinct_titles(titles=[row["title"] for row in rows], parts=parts)
    for row, title in zip(rows, titles, strict=True):
        row["title"] = " ".join(title.split())[:TITLE_LENGTH]
    return rows


def build_feed(*, platform: str) -> tuple[list[str], list[list[str]]]:
    """Return one platform's catalog feed as a header and rows of cells.

    Columns are FEED_FIELDS, by the platform's own COLUMN_NAMES, and its EXTRA_FIELDS.
    Google's feed says of the title and the description whether a language model wrote
    them, writes availability with underscores and adds one shipping column per
    delivery country, empty where no rate covers the weight. Google's, Meta's and
    Bing's leave brand empty, because the shop does not make the pieces.
    Adult products are only in the feeds that flag them, Google's and Pinterest's, and
    nudes are in none of WITHOUT_NUDES.

    Args:
        platform: One of PLATFORMS.
    """
    names = COLUMN_NAMES.get(platform, {})
    fields = (*FEED_FIELDS, *EXTRA_FIELDS.get(platform, ()))
    rows = list_feed_rows()
    countries = (
        sorted({country for row in rows for country in row["shipping"]})
        if platform == GOOGLE
        else []
    )
    header = [
        *(names.get(field, field) for field in fields),
        *[SHIPPING_FIELD] * len(countries),
    ]
    table = []
    for row in rows:
        if row["adult"] and platform not in ADULT_VALUES:
            continue
        if row["is_nude"] and platform in WITHOUT_NUDES:
            continue
        cells = {**row}
        if platform == GOOGLE:
            cells["availability"] = row["availability"].replace(" ", "_")
            for field in ("title", "description"):
                cells[field] = _structured_text(
                    text=row[field], is_ai_written=row["is_ai_written"]
                )
        if platform == BING:
            cells["identifier_exists"] = "FALSE"
        if platform in WITHOUT_BRAND:
            cells["brand"] = ""
        if platform in ONE_COLOUR:
            cells["color"] = row["main_color"]
        if platform in ADULT_VALUES:
            yes, no = ADULT_VALUES[platform]
            cells["adult"] = yes if row["adult"] else no
        table.append(
            [
                *(cells[field] for field in fields),
                *(row["shipping"].get(country, "") for country in countries),
            ]
        )
    return header, table


def _distinct_titles(
    *, titles: Sequence[str], parts: Sequence[Sequence[str]]
) -> list[str]:
    """Return the titles, those that are shared with the parts that tell them apart.

    Args:
        parts: The answer of list_title_parts for each title.
    """
    sharing = defaultdict(list)
    for index, title in enumerate(titles):
        sharing[title.lower()].append(index)
    return [
        ", ".join(
            [
                title,
                *pick_telling_parts(
                    own=parts[index],
                    others=[
                        parts[other]
                        for other in sharing[title.lower()]
                        if other != index
                    ],
                ),
            ]
        )
        for index, title in enumerate(titles)
    ]


def _structured_text(*, text: str, is_ai_written: bool) -> str:
    """Return text in the format of Google's structured title and description."""
    source = AI_SOURCE if is_ai_written else OTHER_SOURCE
    quoted = text.replace('"', '""')
    return f'{source}:"{quoted}"'


def _colour_names(*, values: Sequence[AttributeValue]) -> str:
    """Return colour values as single colours, such as "Brown/Bronze/Green".

    A value that names several colours is taken apart; when that makes more than
    MOST_NAMES, each value gives its first one. Multicoloured names no colour and is
    left out.
    """
    groups = [
        [capfirst(name) for name in re.split(r",\s*|\s*&\s*", value.name) if name]
        for value in values
        if value.slug != MULTICOLOURED_SLUG
    ]
    names = [name for group in groups for name in group]
    if len(names) > MOST_NAMES:
        names = [group[0] for group in groups][:MOST_NAMES]
    return "/".join(names)


def _side(millimetres: int | None) -> str:
    """Return a side in centimetres; empty when unknown or below Google's least."""
    if millimetres is None or millimetres < LEAST_SIDE_MM:
        return ""
    return f"{millimetres / 10:g} cm"


def _shipping_price(*, place: DeliveryDestination, is_free: bool) -> str:
    """Return a country's delivery price in the format of Bing's shipping column."""
    price = "0" if is_free or not place.price else f"{place.price:.2f}"
    return f"{place.country}:{price}"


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
    return [
        absolute_url(getattr(image, PHOTO_RENDITION).url)
        for image in get_gallery(images=images)
    ]
