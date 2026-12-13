from collections import Counter

from django.conf import settings
from django.db.models import Prefetch
from django.urls import reverse

from catalog.models import AttributeValue, Category, ProductImage, ProductVariant
from catalog.selectors import MATERIAL_SLUG, get_category_path, get_product_title
from common.seo import SITE_NAME, absolute_url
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
ID_FIELDS = {"meta": "id", "tiktok": "sku_id"}
PHOTO_RENDITION = "picture_jpeg_1200"
DESCRIPTION_LENGTH = 5000
EXTRA_IMAGES = 10


def list_feed_rows() -> list[dict[str, str]]:
    """Return the catalog as the ad platforms list it, one row per variant.

    A row is keyed by the variant's SKU, the id the pixels and the server events
    report, so a platform can tie an event to its row. Every variant of a
    published product is listed that has a photo and does not travel by freight,
    which the checkout cannot sell; one that is sold out stays, as out of stock.

    Returns:
        Rows with the keys of FEED_FIELDS, default variants first within a
        product. item_group_id is empty for a product with one listed variant.
        The title names the piece as the product page's title does, with the
        size after it when the product has several.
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
            }
        )
    return rows


def _photos(*, variant: ProductVariant) -> list[str]:
    """Return the addresses of the photos a variant's product page shows.

    The variant needs product__images__variants loaded. The styled photos come
    alone when there are any, as on the page.
    """
    images: list[ProductImage] = [
        image
        for image in variant.product.images.all()
        if not image.variants.all() or variant in image.variants.all()
    ]
    shown = [image for image in images if image.is_styled] or images
    return [absolute_url(getattr(image, PHOTO_RENDITION).url) for image in shown]
