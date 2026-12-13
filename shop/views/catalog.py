from collections.abc import Mapping, Sequence
from functools import partial
from typing import Any

from django.conf import settings
from django.db.models import OuterRef, Q, QuerySet, Subquery
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponsePermanentRedirect,
    QueryDict,
)
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.safestring import SafeString

from analytics.conversions import Conversion
from analytics.events import Event, page_events, piece_properties
from analytics.pixels import page_conversion, piece
from catalog.models import (
    Category,
    Collection,
    CollectionProduct,
    Product,
    ProductVariant,
    SlugRedirect,
)
from catalog.selectors import (
    DEFAULT_SORT,
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    SORTS,
    ProductDetail,
    filter_products,
    get_category_branches,
    get_category_path,
    get_product_detail,
    get_product_facets,
    get_product_title,
    list_products,
    search_categories,
    search_products,
)
from common.htmx import fragment_target, redirect_page, render_page, wants_fragment
from common.seo import SITE_NAME, absolute_url, structured_data
from content.selectors import get_home_page, get_product_editorial, list_posts
from reviews.selectors import ProductReviews, get_product_reviews
from shipping.selectors import (
    DeliveryEstimate,
    estimate_shipping,
    get_shipping_quote,
    list_delivery_destinations,
)
from shipping.session import get_visitor_country
from shop import markup
from shop.scale import get_scale_drawing
from shop.templatetags.shop import centimetres, names, without_article
from suppliers.selectors import (
    annotate_sold_out,
    get_allocation_plan,
    get_available_quantities,
)

LOW_STOCK_UNITS = 3
PAGE_SIZE = 24
RELATED_LIMIT = 4
MAX_RESTORED_PAGES = 10
GRID_TARGET = "ul#grid"
LISTING_TEMPLATE = "shop/partials/listing.html"
CONTROL_KEYS = ("q", "sort", "page")
SORT_LABELS = {
    "newest": "Newest",
    "price": "Price, low to high",
    "-price": "Price, high to low",
}
SEARCH_SORT_LABELS = {SEARCH_DEFAULT_SORT: "Best match", **SORT_LABELS}
COLLECTION_DEFAULT_SORT = "selection"
COLLECTION_SORTS = {COLLECTION_DEFAULT_SORT: ("position", "-pk"), **SORTS}
COLLECTION_SORT_LABELS = {COLLECTION_DEFAULT_SORT: "Our selection", **SORT_LABELS}
JOURNAL_LIMIT = 3
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100
SUGGESTED_CATEGORIES = 4
SUGGESTED_PRODUCTS = 4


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


def category(request: HttpRequest, slug: str | None = None) -> HttpResponse:
    """Render a category's product grid, or the whole catalogue without a slug.

    A plain request for page n shows pages 1 to n, so a reloaded or shared link
    restores what was loaded. htmx gets the listing fragment for a filter, sort or
    subcategory change, and only the next cards when "show more" targets the grid.
    A slug the category had before leads permanently to its current one.
    """
    category = None
    if slug:
        category = Category.objects.filter(slug=slug, is_active=True).first()
        if category is None:
            return _moved_category(request, slug=slug)
    listing = _listing(
        request,
        products=list_products(category=category),
        sorts=SORTS,
        labels=SORT_LABELS,
        default_sort=DEFAULT_SORT,
    )
    branches = None if listing["is_more"] else get_category_branches(category=category)
    title = category.name if category else "The collection"
    if branches and branches.root not in (None, category):
        title = f"{title} · {branches.root.name}"
    if category is not None and category.seo_title:
        title = category.seo_title
    path = (
        [row for row in get_category_path(category=category) if row.is_active]
        if category is not None and branches is not None
        else []
    )
    is_curated = (
        category is not None
        and category.parent_id is None
        and not listing["is_filtered"]
        and listing["sort"] == DEFAULT_SORT
    )
    context = {
        **listing,
        "title": title,
        "category": category,
        "branches": branches,
        "ancestors": path[:-1],
        "banner": next((row for row in reversed(path) if row.image), None),
        "structured_data": (
            structured_data(markup.breadcrumbs(crumbs=_category_crumbs(path=path)))
            if path
            else None
        ),
        "lead": (
            list_products().filter(pk=category.lead_product_id).first()
            if is_curated
            else None
        ),
        "sort_query": (
            "" if listing["sort"] == DEFAULT_SORT else f"?sort={listing['sort']}"
        ),
        "is_curated": is_curated,
    }
    return _render_listing(request, "shop/pages/category.html", context)


def collection(request: HttpRequest, slug: str) -> HttpResponse:
    """Render a published collection's product grid, in the order editors gave it.

    The grid has a category's filters, sorts and paging, with the editors' order
    as the default sort. A collection that is not published is not found.
    """
    collection = Collection.objects.filter(slug=slug, is_published=True).first()
    if collection is None:
        raise Http404
    position = CollectionProduct.objects.filter(
        collection=collection, product=OuterRef("pk")
    ).values("sortable_order")[:1]
    listing = _listing(
        request,
        products=list_products()
        .filter(collections=collection)
        .annotate(position=Subquery(position)),
        sorts=COLLECTION_SORTS,
        labels=COLLECTION_SORT_LABELS,
        default_sort=COLLECTION_DEFAULT_SORT,
    )
    path = reverse("shop:collection", args=[collection.slug])
    context = {
        **listing,
        "title": collection.seo_title or collection.name,
        "collection": collection,
        "banner": collection if collection.image else None,
        "structured_data": structured_data(
            markup.breadcrumbs(crumbs=[(collection.name, path)])
        ),
    }
    return _render_listing(request, "shop/pages/collection.html", context)


def search(request: HttpRequest) -> HttpResponse:
    """Render the products matching ?q= with the filters and sort of a category grid.

    Products come best match first. When none matches every word, similar-looking
    ones are shown as close matches; a query too short to search goes to the whole
    catalogue. The page header counts the matches before any filter and names the
    categories the query matches too.
    """
    query = _search_query(request)
    if len(query) < MIN_QUERY_LENGTH:
        return redirect_page(request, "shop:catalog")
    found = search_products(query=query)
    listing = _listing(
        request,
        products=found.products,
        sorts=SEARCH_SORTS,
        labels=SEARCH_SORT_LABELS,
        default_sort=SEARCH_DEFAULT_SORT,
        kept={"q": query},
    )
    context = {
        **listing,
        "title": f"Results for “{query}”",
        "query": query,
        "is_close": found.is_close,
    }
    if not wants_fragment(request):
        context["matches"] = (
            found.products.count() if listing["is_filtered"] else listing["total"]
        )
        context["themes"] = search_categories(query=query, limit=SUGGESTED_CATEGORIES)
        context["conversion"] = page_conversion(request, Conversion.SEARCH)
    return _render_listing(request, "shop/pages/search.html", context)


def search_suggestions(request: HttpRequest) -> HttpResponse:
    """Render the search panel's results for ?q= while the visitor types.

    htmx asks for it from the header search. The answer is always 200, because
    htmx swaps no error, and holds nothing while the query is too short; a plain
    request goes to the search page.
    """
    query = _search_query(request)
    if not wants_fragment(request):
        return redirect(f"{reverse('shop:search')}?{urlencode({'q': query})}")
    panel = None
    if len(query) >= MIN_QUERY_LENGTH:
        found = search_products(query=query)
        panel = {
            "query": query,
            "categories": search_categories(query=query, limit=SUGGESTED_CATEGORIES),
            "products": annotate_sold_out(products=found.products).order_by(
                "is_sold_out", *SEARCH_SORTS[SEARCH_DEFAULT_SORT]
            )[:SUGGESTED_PRODUCTS],
            "total": found.products.count(),
            "is_close": found.is_close,
        }
    return render(request, "shop/partials/search_panel.html#results", {"panel": panel})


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
            _product_data(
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
            return _moved_permanently(
                request, reverse("shop:product", args=[product.slug])
            )
    if product.category is not None:
        path = get_category_path(category=product.category)
        for category in reversed(path):
            if category.is_active:
                return redirect("shop:category", slug=category.slug)
    raise Http404


def _moved_category(request: HttpRequest, *, slug: str) -> HttpResponse:
    """Send a visitor from a category's old slug on to its current one.

    Raises:
        Http404: when no active category had the slug.
    """
    moved = (
        SlugRedirect.objects.filter(old_slug=slug, category__is_active=True)
        .select_related("category")
        .first()
    )
    if moved is None:
        raise Http404
    return _moved_permanently(
        request, reverse("shop:category", args=[moved.category.slug])
    )


def _moved_permanently(request: HttpRequest, path: str) -> HttpResponse:
    """Redirect permanently to path, keeping the request's query string."""
    query = request.GET.urlencode()
    return HttpResponsePermanentRedirect(f"{path}?{query}" if query else path)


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
    quantity = quantities[variant.pk]
    return quantity is None or quantity > 0


def _product_data(
    *,
    product: Product,
    detail: ProductDetail,
    variant: ProductVariant,
    path: Sequence[Category],
    quantities: Mapping[int, int | None],
    description: str,
    reviews: ProductReviews,
) -> SafeString:
    """Return the product, its offers and its breadcrumb trail as schema.org JSON.

    variant is the one shown; every variant of the product is listed as an offer
    with the return policy and, unless it travels by freight, what its delivery
    costs and how long it takes in each country. The published reviews the page
    shows come with their average rating.
    """
    name = without_article(product.name)
    url = absolute_url(reverse("shop:product", args=[product.slug]))
    countries = [place.country for place in list_delivery_destinations()]
    piece = {
        "@type": "Product",
        "name": name,
        "url": url,
        "image": [absolute_url(image.picture.src) for image in detail.gallery],
        "description": description,
        "sku": variant.sku,
        "brand": {"@type": "Brand", "name": markup.BRAND},
        "offers": [
            _offer_data(
                product=product,
                variant=offered,
                url=url,
                countries=countries,
                is_in_stock=_is_in_stock(offered, quantities),
            )
            for offered in detail.variants
        ],
    }
    measures = {
        "weight": markup.measure(value=variant.weight_grams, unit="GRM"),
        "height": markup.measure(value=variant.height_mm, unit="MMT"),
        "width": markup.measure(value=variant.width_mm, unit="MMT"),
        "depth": markup.measure(value=variant.depth_mm, unit="MMT"),
    }
    piece.update({key: value for key, value in measures.items() if value})
    piece.update(markup.ratings(reviews=reviews))
    if detail.materials:
        piece["material"] = names(detail.materials)
    if product.category is not None:
        piece["category"] = product.category.name
    trail = markup.breadcrumbs(
        crumbs=[
            *_category_crumbs(path=path),
            (name, reverse("shop:product", args=[product.slug])),
        ]
    )
    return structured_data({"@graph": [piece, trail]})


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


def _category_crumbs(*, path: Sequence[Category]) -> list[tuple[str, str]]:
    """Return a label and path per category on path, for markup.breadcrumbs."""
    return [
        (category.name, reverse("shop:category", args=[category.slug]))
        for category in path
    ]


def _offer_data(
    *,
    product: Product,
    variant: ProductVariant,
    url: str,
    countries: Sequence[str],
    is_in_stock: bool,
) -> dict[str, Any]:
    """Return one variant as a schema.org Offer sold by the shop."""
    offer = {
        "@type": "Offer",
        "url": url,
        "sku": variant.sku,
        "price": str(variant.price),
        "priceCurrency": settings.STORE_CURRENCY,
        "availability": "https://schema.org/InStock"
        if is_in_stock
        else "https://schema.org/OutOfStock",
        "itemCondition": "https://schema.org/NewCondition",
        "seller": {"@id": markup.store_id()},
        "hasMerchantReturnPolicy": markup.return_policy(countries=countries),
    }
    if not variant.is_freight_only and variant.weight_grams:
        details = markup.shipping_details(
            destinations=list_delivery_destinations(weight_grams=variant.weight_grams),
            is_free=product.has_free_shipping,
        )
        if details:
            offer["shippingDetails"] = details
    return offer


def _listing(
    request: HttpRequest,
    *,
    products: QuerySet[Product],
    sorts: Mapping[str, Sequence[Any]],
    labels: Mapping[str, str],
    default_sort: str,
    kept: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Filter, sort and page products from the query string into grid context.

    A plain request for page n holds pages 1 to n; "show more" holds only the next
    cards. kept are parameters every link of the grid carries, such as q.
    """
    sort = request.GET.get("sort", "")
    if sort not in labels:
        sort = default_sort
    selected = {
        key: request.GET.getlist(key) for key in request.GET if key not in CONTROL_KEYS
    }
    is_more = fragment_target(request) == GRID_TARGET
    facets = []
    if not is_more:
        facets = get_product_facets(products=products, selected=selected)
        selected = {
            facet.key: [option.value for option in facet.options if option.is_selected]
            for facet in facets
        }
    products = filter_products(products=products, selected=selected)
    total = products.count()
    page = _page_number(request, total=total)
    first = page if is_more else 1
    page = page if is_more else min(page, MAX_RESTORED_PAGES)
    shown = min(page * PAGE_SIZE, total)
    url = partial(
        _listing_url,
        request.path,
        sort=sort,
        default_sort=default_sort,
        kept=kept or {},
    )
    return {
        "facets": facets,
        "chips": [
            {
                "label": option.label,
                "url": url(
                    selected={
                        **selected,
                        facet.key: [
                            value
                            for value in selected[facet.key]
                            if value != option.value
                        ],
                    }
                ),
            }
            for facet in facets
            for option in facet.options
            if option.is_selected
        ],
        "sort": sort,
        "sorts": labels,
        "products": annotate_sold_out(products=products).order_by(
            "is_sold_out", *sorts[sort]
        )[(first - 1) * PAGE_SIZE : shown],
        "total": total,
        "shown": shown,
        "has_pager": total > PAGE_SIZE,
        "clear_url": url(selected={}),
        "next_url": url(selected=selected, page=page + 1) if shown < total else "",
        "is_filtered": any(selected.values()),
        "is_more": is_more,
        "url": url(selected=selected, page=page),
    }


def _render_listing(
    request: HttpRequest, template_name: str, context: dict[str, Any]
) -> HttpResponse:
    """Render a grid page, or for htmx its listing or next cards with their URL."""
    partial_name = "more" if context["is_more"] else "fragment"
    if not wants_fragment(request):
        return render_page(request, template_name, context, partial=partial_name)
    response = render_page(request, LISTING_TEMPLATE, context, partial=partial_name)
    header = "HX-Replace-Url" if context["is_more"] else "HX-Push-Url"
    response[header] = context["url"]
    return response


def _search_query(request: HttpRequest) -> str:
    """Read ?q= with its spaces collapsed, cut to MAX_QUERY_LENGTH characters."""
    return " ".join(request.GET.get("q", "").split())[:MAX_QUERY_LENGTH]


def _variant_id(request: HttpRequest) -> int | None:
    """Read the variant query parameter; None when it is missing or no number."""
    try:
        return int(request.GET["variant"])
    except (KeyError, ValueError):
        return None


def _page_number(request: HttpRequest, *, total: int) -> int:
    """Read the page query parameter, kept between 1 and the last page."""
    last = max(-(-total // PAGE_SIZE), 1)
    try:
        return min(max(int(request.GET.get("page", 1)), 1), last)
    except ValueError:
        return 1


def _listing_url(
    path: str,
    *,
    selected: Mapping[str, Sequence[str]],
    sort: str,
    default_sort: str,
    kept: Mapping[str, str],
    page: int = 1,
) -> str:
    """Return path with the query of that selection, leaving out the defaults."""
    query = QueryDict(mutable=True)
    for key, value in kept.items():
        query[key] = value
    for key, values in selected.items():
        query.setlist(key, values)
    if sort != default_sort:
        query["sort"] = sort
    if page > 1:
        query["page"] = str(page)
    return f"{path}?{query.urlencode()}" if query else path
