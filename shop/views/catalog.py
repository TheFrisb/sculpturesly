from collections.abc import Mapping
from typing import Any

from django.conf import settings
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
    get_active_category_path,
    get_product_detail,
    get_product_title,
)
from catalog.templatetags.pieces import centimetres, names
from common.htmx import render_page, wants_fragment
from common.requests import read_id
from common.seo import SITE_NAME, absolute_url, moved_permanently, structured_data
from common.templatetags.formats import without_article
from content.selectors import get_home_page, get_product_editorial, list_posts
from discovery.selectors import (
    get_home_links,
    get_menu,
    get_page_url,
    get_picker,
    get_piece_links,
)
from quotes.selectors import get_due_day, list_open_quotes
from quotes.session import get_quote_tokens, get_request_user
from reviews.selectors import get_product_reviews
from shipping.selectors import (
    DeliveryEstimate,
    estimate_shipping,
    get_shipping_quote,
    list_delivery_destinations,
)
from shipping.session import get_visitor_country
from shop import markup
from shop.copy import story
from shop.scale import get_scale_drawing
from suppliers.selectors import (
    get_allocation_plan,
    get_available_quantities,
    is_sellable,
)

LOW_STOCK_UNITS = 3
JOURNAL_LIMIT = 3


def home(request: HttpRequest) -> HttpResponse:
    """Render the home page from its stored content.

    ?room= or ?subject= picks in the picker, and ?price= sets its price limit. htmx
    receives the picker alone, with the address that opens it again.
    """
    picker = get_picker(
        room=request.GET.get("room", ""),
        subject=request.GET.get("subject", ""),
        price=request.GET.get("price", ""),
    )
    if wants_fragment(request):
        response = render_page(
            request, "shop/pages/home.html", {"picker": picker}, partial="picker"
        )
        if picker is not None:
            response["HX-Replace-Url"] = f"{picker.pick.limit.url}#places"
        return response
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
    menu = get_menu()
    context = {
        "menu": menu,
        "page": get_home_page(),
        "picker": picker,
        "links": get_home_links(menu=menu),
        "casting_steps": story.CASTING_STEPS,
        "structured_data": structured_data({"@graph": [site, store]}),
    }
    return render_page(request, "shop/pages/home.html", context, partial="picker")


def product(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a published product with the variant selected by ?variant=.

    Delivery is quoted to the visitor's country. A former slug redirects permanently to
    the current one, and an unpublished product redirects to its nearest active
    category.
    """
    product = (
        Product.objects.select_related("category", "product_type")
        .filter(slug=slug)
        .first()
    )
    if product is None or not product.is_published:
        return _moved_product(request, slug=slug, product=product)
    detail = get_product_detail(product=product, variant_id=read_id(request, "variant"))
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
    if product.category is not None:
        path = get_active_category_path(category=product.category)
    is_available = variant is not None and _is_in_stock(variant, quantities)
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
        "is_available": is_available,
        "units_left": _units_left(variant, quantities),
        "delivery": _delivery(request, product=product, variant=variant),
        **_quote_context(request, product=product, variant=variant),
        "sold_out_ids": {
            option.pk
            for option in detail.variants
            if not _is_in_stock(option, quantities)
        },
        "currency": settings.STORE_CURRENCY,
        "path": path,
        "section_url": get_page_url(page=path[0]) if path else "",
        "links": get_piece_links(detail=detail, path=path, is_available=is_available),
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


def _quote_context(
    request: HttpRequest, *, product: Product, variant: ProductVariant | None
) -> dict[str, Any]:
    """Return what the page of a piece without a delivery price online says about it.

    open_quote is the visitor's own request for the piece, if one is open.
    """
    if (
        variant is None
        or not variant.is_freight_only
        or not product.product_type.is_shipping_required
    ):
        return {"needs_quote": False}
    return {
        "needs_quote": True,
        "quote_due": get_due_day(),
        "open_quote": list_open_quotes(
            user=get_request_user(request), tokens=get_quote_tokens(request)
        )
        .filter(lines__variant=variant)
        .first(),
    }


def _moved_product(
    request: HttpRequest, *, slug: str, product: Product | None
) -> HttpResponse:
    """Redirect from a product URL that has no published product.

    A former slug redirects permanently, keeping the query string. An unpublished
    product redirects temporarily to its nearest active category, since it may be
    published again.

    Raises:
        Http404: when there is no redirect target.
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
        path = get_active_category_path(category=product.category)
        if path:
            return redirect("shop:category", slug=path[-1].slug)
    raise Http404


def _summary(*, name: str, material: str, variant: ProductVariant | None) -> str:
    """Build a fallback description from the product's facts."""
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
    """Return the variant's available units when LOW_STOCK_UNITS or fewer, else None."""
    if variant is None:
        return None
    quantity = quantities[variant.pk]
    if quantity is None or not 0 < quantity <= LOW_STOCK_UNITS:
        return None
    return quantity


def _is_in_stock(variant: ProductVariant, quantities: Mapping[int, int | None]) -> bool:
    """Return whether the variant is sellable, from get_available_quantities."""
    return is_sellable(quantities[variant.pk])


def _delivery(
    request: HttpRequest, *, product: Product, variant: ProductVariant | None
) -> DeliveryEstimate | None:
    """Estimate delivery of one unit to the visitor's country; None when unavailable."""
    country = get_visitor_country(request)
    if variant is None or variant.is_freight_only or not country:
        return None
    variant.product = product
    plan = get_allocation_plan(lines=[(variant, 1)])
    return estimate_shipping(quote=get_shipping_quote(plan=plan, country=country))
