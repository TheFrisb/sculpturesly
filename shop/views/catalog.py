import re
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from analytics.conversions import Conversion
from analytics.events import Event, page_events, piece_properties
from analytics.pixels import page_conversion, piece
from cart.models import CartLine
from cart.session import get_request_cart
from catalog.models import (
    Product,
    ProductVariant,
)
from catalog.selectors import (
    find_product_by_sku_ending,
    get_active_category_path,
    get_category_path,
    get_distinct_title,
    get_product_detail,
    get_product_title,
)
from catalog.templatetags.pieces import centimetres, names
from common.countries import EU_COUNTRIES
from common.htmx import redirect_page, render_page, wants_fragment
from common.requests import read_id
from common.seo import moved_permanently, structured_data, website
from common.slugs import find_by_slug, find_moved
from common.templatetags.formats import without_article
from content.models import Post
from content.selectors import (
    ProductEditorial,
    get_home_page,
    get_product_editorial,
    list_company,
    list_home_pairs,
)
from discovery.selectors import (
    PieceLinks,
    get_home_links,
    get_menu,
    get_page_url,
    get_picker,
    get_piece_links,
    get_piece_traits,
    list_namesakes,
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
from shipping.session import get_visitor_country, remember_visitor_country
from shop import markup
from shop.forms import DeliveryCountryForm
from shop.journal import get_piece_questions
from shop.scale import get_size_outline, get_stance, shows_height
from suppliers.selectors import (
    get_allocation_plan,
    get_available_quantities,
    is_sellable,
)

LOW_STOCK_UNITS = 3
SHORT_SKU = re.compile(r"[a-z]-?\d$")
TELLING_WORD_LENGTH = 5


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
    site = website() | {"publisher": {"@id": markup.store_id()}}
    store = markup.store(
        countries=[place.country for place in list_delivery_destinations()]
    )
    menu = get_menu()
    context = {
        "menu": menu,
        "page": get_home_page(),
        "picker": picker,
        "links": get_home_links(menu=menu),
        "pairs": list_home_pairs(),
        "round": uuid4(),
        "company": list_company(),
        "structured_data": structured_data({"@graph": [site, store]}),
    }
    return render_page(request, "shop/pages/home.html", context, partial="picker")


def product(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a published product with the variant selected by ?variant=.

    Delivery is quoted to the visitor's country. htmx receives the "cart_state"
    fragment, which says whether the piece is in the cart. A former slug redirects
    permanently to the current one, and an unpublished product redirects to the piece
    that replaced it or to its nearest active category.
    """
    product = (
        Product.objects.select_related("category", "product_type", "replaced_by")
        .filter(slug=slug)
        .first()
    )
    if product is None or not product.is_published:
        return _moved_product(request, slug=slug, product=product)
    detail = get_product_detail(product=product, variant_id=read_id(request, "variant"))
    variant = detail.variant
    quantities = get_available_quantities(variants=detail.variants)
    in_cart = _cart_context(request, variant=variant, quantities=quantities)
    if wants_fragment(request):
        context = {"product": product, "variant": variant, **in_cart}
        return render_page(
            request, "shop/pages/product.html", context, partial="cart_state"
        )
    whole_path = []
    if product.category is not None:
        whole_path = get_category_path(category=product.category)
    path = [row for row in whole_path if row.is_active]
    stance = get_stance(image=detail.cutout) if detail.cutout else None
    namesakes = list_namesakes(detail=detail)
    lies_flat = (
        variant is not None
        and stance is not None
        and bool(variant.height_mm)
        and not shows_height(variant=variant, stance=stance)
    )
    photos = sorted(detail.images, key=lambda photo: photo != detail.cutout)
    is_available = variant is not None and _is_in_stock(variant, quantities)
    name = without_article(product.name)
    material = names(detail.materials)
    reviews = get_product_reviews(product=product)
    description = product.description or _summary(
        name=name, material=material, variant=variant
    )
    traits = get_piece_traits(product=product, path=whole_path)
    links = get_piece_links(
        detail=detail,
        path=path,
        is_available=is_available,
        shown=[namesake.variant.product for namesake in namesakes],
        traits=traits,
    )
    editorial = get_product_editorial(product=product, materials=detail.materials)
    questions = {}
    if variant is not None:
        questions = get_piece_questions(
            product=product,
            facts=_list_facts(links=links, editorial=editorial),
            traits=traits,
        )
    title = get_product_title(name=name, materials=detail.materials, path=path)
    delivery = _delivery_context(request, product=product, variant=variant)
    rates = {}
    if variant is not None and variant.weight_grams and delivery["destinations"]:
        rates = {variant.weight_grams: delivery["destinations"]}
    context = {
        "product": product,
        "description": description,
        "detail": detail,
        "variant": variant,
        "title": get_distinct_title(title=title, name=name, detail=detail),
        "is_available": is_available,
        "units_left": _units_left(variant, quantities),
        **delivery,
        **_quote_context(request, product=product, variant=variant),
        **in_cart,
        "sold_out_ids": {
            option.pk
            for option in detail.variants
            if not _is_in_stock(option, quantities)
        },
        "path": path,
        "section_url": get_page_url(page=path[0]) if path else "",
        "links": links,
        "photos": photos,
        "outline": get_size_outline(variant=variant) if variant is not None else None,
        "lies_flat": lies_flat,
        "namesakes": namesakes,
        "namesake_heights": _height_range(
            [namesake.variant.height_mm for namesake in namesakes]
        ),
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
                facts=links.facts,
                rates=rates,
            )
            if variant is not None
            else None
        ),
        "editorial": editorial,
        "questions": questions,
        "conversion": (
            page_conversion(request, Conversion.VIEW_CONTENT, items=[piece(variant)])
            if variant is not None
            else None
        ),
        "analytics_events": (
            page_events(
                Event.PRODUCT_VIEWED,
                **piece_properties(variant),
                stories=[row.post.pk for rows in questions.values() for row in rows],
            )
            if variant is not None
            else []
        ),
    }
    return render(request, "shop/pages/product.html", context)


@require_POST
def delivery_country(request: HttpRequest, slug: str) -> HttpResponse:
    """Remember the delivery country picked on a product page and quote it again.

    htmx receives the "delivery" fragment; without it the product page opens again, as
    it does for an unknown country or variant. An unknown country is not remembered.
    A former slug works too, for a page that was open while it changed.
    """
    product = find_by_slug(
        rows=Product.objects.filter(is_published=True).select_related("product_type"),
        slug=slug,
    )
    if product is None:
        raise Http404
    form = DeliveryCountryForm(request.POST)
    variant = None
    if form.is_valid():
        remember_visitor_country(request, form.cleaned_data["country"])
        variant = ProductVariant.objects.filter(
            pk=form.cleaned_data["variant"], product=product
        ).first()
    if not wants_fragment(request) or variant is None:
        url = reverse("shop:product", args=[product.slug])
        if variant is not None and not variant.is_default:
            url = f"{url}?variant={variant.pk}"
        return redirect_page(request, url)
    variant.product = product
    context = {
        "product": product,
        "variant": variant,
        "is_available": _is_in_stock(
            variant, get_available_quantities(variants=[variant])
        ),
        **_delivery_context(request, product=product, variant=variant),
    }
    return render_page(request, "shop/pages/product.html", context, partial="delivery")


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

    A former slug redirects permanently, keeping the query string, and so does an
    address of an earlier shop that ends in a SKU. An unpublished product redirects
    permanently to the published piece that replaced it, and otherwise temporarily to
    its nearest active category, since it may be published again.

    Raises:
        Http404: when there is no redirect target.
    """
    if product is None:
        pieces = Product.objects.select_related("category", "replaced_by")
        product = find_moved(rows=pieces, slug=slug) or _find_by_sku(slug=slug)
        if product is None:
            raise Http404
        if product.is_published:
            return moved_permanently(
                request, reverse("shop:product", args=[product.slug])
            )
    successor = product.replaced_by
    if successor is not None and successor.is_published:
        return moved_permanently(
            request, reverse("shop:product", args=[successor.slug])
        )
    if product.category is not None:
        path = get_active_category_path(category=product.category)
        if path:
            return redirect("shop:category", slug=path[-1].slug)
    raise Http404


def _find_by_sku(*, slug: str) -> Product | None:
    """Return the product whose SKU ends an address, or None when it may be a mistake.

    An address that ends in a letter and one digit can be a mistyped name: the end of
    goblin-with-legs-up-2 reads as the SKU UP-2. It counts only when it shares a word of
    TELLING_WORD_LENGTH letters or more with the piece's own address.
    """
    product = find_product_by_sku_ending(slug=slug)
    if product is None or not SHORT_SKU.search(slug.lower()):
        return product
    shared = set(slug.lower().split("-")) & set(product.slug.split("-"))
    is_alike = any(len(word) >= TELLING_WORD_LENGTH for word in shared)
    return product if is_alike else None


def _list_facts(*, links: PieceLinks, editorial: ProductEditorial) -> set[str]:
    """Return the values of Post.Fact that have a place of their own on a piece's page.

    Size and weight always have one, the filter values and the care of the material
    when they are known.
    """
    facts = {Post.Fact.SIZE.value, Post.Fact.WEIGHT.value}
    names = {fact.name for fact in links.facts}
    for fact in (Post.Fact.MATERIAL, Post.Fact.OUTDOORS):
        if fact.label in names:
            facts.add(fact.value)
    if editorial.craft is not None and editorial.craft.care_text:
        facts.add(Post.Fact.CARE.value)
    return facts


def _summary(*, name: str, material: str, variant: ProductVariant | None) -> str:
    """Build a fallback description from the product's facts."""
    facts = name
    if material:
        facts += f" in {material.lower()}"
    if variant is not None and variant.height_mm:
        facts += f", {centimetres(variant.height_mm)} cm tall"
    return (
        f"{facts}. Delivered across the European Union, with "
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


def _height_range(heights: Sequence[int | None]) -> str:
    """Return the known heights in millimetres as "28 to 133 cm"; empty without any."""
    known = [height for height in heights if height]
    if not known:
        return ""
    least, most = centimetres(min(known)), centimetres(max(known))
    return f"{least} cm" if least == most else f"{least} to {most} cm"


def _cart_context(
    request: HttpRequest,
    *,
    variant: ProductVariant | None,
    quantities: Mapping[int, int | None],
) -> dict[str, Any]:
    """Return how many of a variant are in the visitor's cart, and if one more fits."""
    cart = get_request_cart(request)
    line = (
        CartLine.objects.filter(cart=cart, variant=variant).first()
        if cart is not None and variant is not None
        else None
    )
    in_cart = line.quantity if line else 0
    available = quantities[variant.pk] if variant is not None else 0
    return {
        "in_cart": in_cart,
        "takes_another": available is None or available > in_cart,
    }


def _is_in_stock(variant: ProductVariant, quantities: Mapping[int, int | None]) -> bool:
    """Return whether the variant is sellable, from get_available_quantities."""
    return is_sellable(quantities[variant.pk])


def _delivery_context(
    request: HttpRequest, *, product: Product, variant: ProductVariant | None
) -> dict[str, Any]:
    """Return the delivery line: the countries to pick from and what one unit costs.

    destinations is empty for a piece that is not sold with a delivery price online.
    asked_countries are the EU countries that a parcel this heavy has no price for yet.
    """
    if (
        variant is None
        or variant.is_freight_only
        or not product.product_type.is_shipping_required
    ):
        return {"destinations": [], "delivery": None, "delivery_country": ""}
    country = get_visitor_country(request)
    destinations = list_delivery_destinations(weight_grams=variant.weight_grams)
    priced = {place.country for place in destinations}
    return {
        "destinations": destinations,
        "asked_countries": {
            code: name for code, name in EU_COUNTRIES.items() if code not in priced
        },
        "delivery_country": country,
        "delivery": _delivery(product=product, variant=variant, country=country),
    }


def _delivery(
    *, product: Product, variant: ProductVariant, country: str
) -> DeliveryEstimate | None:
    """Estimate delivery of one unit to a country; None when unavailable."""
    if not country:
        return None
    variant.product = product
    plan = get_allocation_plan(lines=[(variant, 1)])
    return estimate_shipping(quote=get_shipping_quote(plan=plan, country=country))
