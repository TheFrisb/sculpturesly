from collections.abc import Mapping, Sequence
from functools import partial
from typing import Any

from django.db.models import Q, QuerySet
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode

from catalog.models import Category, Product
from catalog.selectors import (
    DEFAULT_SORT,
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    SORTS,
    filter_products,
    get_category_branches,
    get_category_path,
    get_product_detail,
    get_product_facets,
    list_products,
    search_categories,
    search_products,
)
from common.htmx import fragment_target, redirect_page, render_page, wants_fragment
from content.selectors import get_home_page, get_product_editorial
from shop.scale import get_scale_drawing
from suppliers.selectors import annotate_sold_out, get_available_quantities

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
MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 100
SUGGESTED_CATEGORIES = 4
SUGGESTED_PRODUCTS = 4


def home(request: HttpRequest) -> HttpResponse:
    """Render the home page from its content rows."""
    return render(request, "shop/pages/home.html", {"page": get_home_page()})


def category(request: HttpRequest, slug: str | None = None) -> HttpResponse:
    """Render a category's product grid, or the whole catalogue without a slug.

    A plain request for page n shows pages 1 to n, so a reloaded or shared link
    restores what was loaded. htmx gets the listing fragment for a filter, sort or
    subcategory change, and only the next cards when "show more" targets the grid.
    """
    category = get_object_or_404(Category, slug=slug, is_active=True) if slug else None
    listing = _listing(
        request,
        products=list_products(category=category),
        sorts=SORTS,
        labels=SORT_LABELS,
        default_sort=DEFAULT_SORT,
    )
    is_curated = (
        category is not None
        and category.parent_id is None
        and not listing["is_filtered"]
        and listing["sort"] == DEFAULT_SORT
    )
    context = {
        **listing,
        "title": category.name if category else "The collection",
        "category": category,
        "branches": (
            None if listing["is_more"] else get_category_branches(category=category)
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

    The page shows the variant's photos, facts and stock, the written parts the
    product and its material have, a drawing of its size and four related pieces
    from its top-level category, those of its own category first.
    """
    product = get_object_or_404(
        Product.objects.select_related("category", "product_type"),
        slug=slug,
        is_published=True,
    )
    detail = get_product_detail(product=product, variant_id=_variant_id(request))
    variant = detail.variant
    available = 0
    scale = None
    if variant is not None:
        available = get_available_quantities(variants=[variant])[variant.pk]
        if detail.cutout is not None:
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
    context = {
        "product": product,
        "detail": detail,
        "variant": variant,
        "is_available": available is None or available > 0,
        "path": path,
        "editorial": get_product_editorial(product=product, materials=detail.materials),
        "scale": scale,
        "related": related,
    }
    return render(request, "shop/pages/product.html", context)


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
