from collections.abc import Mapping

from django.conf import settings
from django.db.models import Q
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
)
from django.shortcuts import redirect, render
from django.urls import reverse

from analytics.conversions import Conversion
from analytics.events import Event, page_events, piece_properties
from analytics.pixels import page_conversion, piece
from catalog.models import (
    Product,
    ProductVariant,
    SlugRedirect,
)
from catalog.selectors import (
    DEFAULT_SORT,
    SORTS,
    get_category_path,
    get_product_detail,
    get_product_title,
    list_products,
)
from catalog.templatetags.pieces import centimetres, names
from common.seo import SITE_NAME, absolute_url, moved_permanently, structured_data
from common.templatetags.formats import without_article
from content.selectors import get_home_page, get_product_editorial, list_posts
from reviews.selectors import get_product_reviews
from shipping.selectors import (
    DeliveryEstimate,
    estimate_shipping,
    get_shipping_quote,
    list_delivery_destinations,
)
from shipping.session import get_visitor_country
from shop import markup
from shop.scale import get_scale_drawing
from suppliers.selectors import (
    annotate_sold_out,
    get_allocation_plan,
    get_available_quantities,
    is_sellable,
)

LOW_STOCK_UNITS = 3
RELATED_LIMIT = 4
JOURNAL_LIMIT = 3


def home(request: HttpRequest) -> HttpResponse:
    """Render the home page from its content rows."""
    home_url = absolute_url(reverse("shop:home"))
    site = {
        "@type": "WebSite",
        "@id": absolute_url("/#website"),
        "name": SITE_NAME,
        "url": home_url,
        "publisher": {"@id": markup.store_id()},
    }
    store = markup.store(
        countries=[place.country for place in list_delivery_destinations()]
    )
    context = {
        "page": get_home_page(),
        "structured_data": structured_data({"@graph": [site, store]}),
    }
    return render(request, "shop/pages/home.html", context)


def product(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a published product with the variant picked by ?variant=.

    The page shows the variant's photos, facts and stock, what delivery to the
    visitor's country costs and when it would arrive, the written parts the
    product and its material have, a drawing of its size, its published reviews,
    the newest journal stories that feature it, and four related pieces from its
    top-level category, those of its own category first. A slug the
    product had before leads permanently to its current one, and a product taken
    off sale leads to its category.
    """
    product = (
        Product.objects.select_related("category", "product_type")
        .filter(slug=slug)
        .first()
    )
    if product is None or not product.is_published:
        return _moved_product(request, slug=slug, product=product)
    detail = get_product_detail(product=product, variant_id=_variant_id(request))
    variant = detail.variant
    quantities = get_available_quantities(variants=detail.variants)
    scale = None
    if variant is not None and detail.cutout is not None:
        scale = get_scale_drawing(
            height_mm=variant.height_mm,
            width_mm=variant.width_mm,
            depth_mm=variant.depth_mm,
        )
    path = []
    related = []
    if product.category is not None:
        path = [
            category
            for category in get_category_path(category=product.category)
            if category.is_active
        ]
    if path:
        related = (
            annotate_sold_out(
                products=list_products(category=path[0]).exclude(pk=product.pk)
            )
            .annotate(is_other=~Q(category=product.category))
            .order_by("is_other", "is_sold_out", *SORTS[DEFAULT_SORT])[:RELATED_LIMIT]
        )
    name = without_article(product.name)
    material = names(detail.materials)
    reviews = get_product_reviews(product=product)
    description = product.description or _summary(
        name=name, material=material, variant=variant
    )
    context = {
        "product": product,
        "description": description,
        "detail": detail,
        "variant": variant,
        "title": get_product_title(name=name, materials=detail.materials, path=path),
        "is_available": variant is not None and _is_in_stock(variant, quantities),
        "units_left": _units_left(variant, quantities),
        "delivery": _delivery(request, product=product, variant=variant),
        "sold_out_ids": {
            option.pk
            for option in detail.variants
            if not _is_in_stock(option, quantities)
        },
        "currency": settings.STORE_CURRENCY,
        "path": path,
        "reviews": reviews,
        "structured_data": (
            markup.product_data(
                product=product,
                detail=detail,
                variant=variant,
                path=path,
                quantities=quantities,
                description=description,
                reviews=reviews,
            )
            if variant is not None
            else None
        ),
        "editorial": get_product_editorial(product=product, materials=detail.materials),
        "posts": list_posts().filter(products=product)[:JOURNAL_LIMIT],
        "scale": scale,
        "related": related,
        "conversion": (
            page_conversion(request, Conversion.VIEW_CONTENT, items=[piece(variant)])
            if variant is not None
            else None
        ),
        "analytics_events": (
            page_events(Event.PRODUCT_VIEWED, **piece_properties(variant))
            if variant is not None
            else []
        ),
    }
    return render(request, "shop/pages/product.html", context)


def _moved_product(
    request: HttpRequest, *, slug: str, product: Product | None
) -> HttpResponse:
    """Send a visitor from a product address that shows nothing to where it went.

    An old slug leads permanently to the product's current one, keeping the query.
    A product taken off sale leads to the nearest active category above it; only
    for now, since it may come back.

    Raises:
        Http404: when the address leads nowhere.
    """
    if product is None:
        moved = (
            SlugRedirect.objects.filter(old_slug=slug, product__isnull=False)
            .select_related("product__category")
            .first()
        )
        if moved is None:
            raise Http404
        product = moved.product
        if product.is_published:
            return moved_permanently(
                request, reverse("shop:product", args=[product.slug])
            )
    if product.category is not None:
        path = get_category_path(category=product.category)
        for category in reversed(path):
            if category.is_active:
                return redirect("shop:category", slug=category.slug)
    raise Http404


def _summary(*, name: str, material: str, variant: ProductVariant | None) -> str:
    """Describe a product that has no written description, from its facts."""
    facts = name
    if material:
        facts += f" in {material.lower()}"
    if variant is not None and variant.height_mm:
        facts += f", {centimetres(variant.height_mm)} cm tall"
    return (
        f"{facts}. Delivered insured across the European Union, with "
        f"{markup.RETURN_DAYS} days to change your mind."
    )


def _units_left(
    variant: ProductVariant | None, quantities: Mapping[int, int | None]
) -> int | None:
    """Return how many units of variant are left when LOW_STOCK_UNITS or fewer."""
    if variant is None:
        return None
    quantity = quantities[variant.pk]
    if quantity is None or not 0 < quantity <= LOW_STOCK_UNITS:
        return None
    return quantity


def _is_in_stock(variant: ProductVariant, quantities: Mapping[int, int | None]) -> bool:
    """Tell whether a variant can be bought, from get_available_quantities."""
    return is_sellable(quantities[variant.pk])


def _delivery(
    request: HttpRequest, *, product: Product, variant: ProductVariant | None
) -> DeliveryEstimate | None:
    """Quote one unit of the variant to the visitor's country, as the cart would.

    None when the country is unknown, the variant travels by freight, or no
    stock or rate can deliver it there.
    """
    country = get_visitor_country(request)
    if variant is None or variant.is_freight_only or not country:
        return None
    variant.product = product
    plan = get_allocation_plan(lines=[(variant, 1)])
    return estimate_shipping(quote=get_shipping_quote(plan=plan, country=country))


def _variant_id(request: HttpRequest) -> int | None:
    """Read the variant query parameter; None when it is missing or no number."""
    try:
        return int(request.GET["variant"])
    except (KeyError, ValueError):
        return None
