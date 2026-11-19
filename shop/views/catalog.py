from collections.abc import Mapping, Sequence
from functools import partial

from django.db.models import Q
from django.http import HttpRequest, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, render

from catalog.models import Category, Product
from catalog.selectors import (
    DEFAULT_SORT,
    SORTS,
    filter_products,
    get_category_branches,
    get_category_path,
    get_product_detail,
    get_product_facets,
    list_products,
)
from common.htmx import fragment_target, render_page, wants_fragment
from content.selectors import get_home_page, get_product_editorial
from shop.scale import get_scale_drawing
from suppliers.selectors import annotate_sold_out, get_available_quantities

PAGE_SIZE = 24
RELATED_LIMIT = 4
MAX_RESTORED_PAGES = 10
GRID_TARGET = "ul#grid"
CONTROL_KEYS = ("sort", "page")
SORT_LABELS = {
    "newest": "Newest",
    "price": "Price, low to high",
    "-price": "Price, high to low",
}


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
    sort = request.GET.get("sort", "")
    if sort not in SORTS:
        sort = DEFAULT_SORT
    selected = {
        key: request.GET.getlist(key) for key in request.GET if key not in CONTROL_KEYS
    }
    is_more = fragment_target(request) == GRID_TARGET
    products = list_products(category=category)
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
    is_filtered = any(selected.values())
    is_curated = (
        category is not None
        and category.parent_id is None
        and not is_filtered
        and sort == DEFAULT_SORT
    )
    url = partial(_listing_url, request.path, sort=sort)
    context = {
        "title": category.name if category else "The collection",
        "category": category,
        "branches": None if is_more else get_category_branches(category=category),
        "lead": (
            list_products().filter(pk=category.lead_product_id).first()
            if is_curated
            else None
        ),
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
        "sorts": SORT_LABELS,
        "sort_query": "" if sort == DEFAULT_SORT else f"?sort={sort}",
        "products": annotate_sold_out(products=products).order_by(
            "is_sold_out", *SORTS[sort]
        )[(first - 1) * PAGE_SIZE : shown],
        "total": total,
        "shown": shown,
        "has_pager": total > PAGE_SIZE,
        "clear_url": url(selected={}),
        "next_url": url(selected=selected, page=page + 1) if shown < total else "",
        "is_filtered": is_filtered,
        "is_curated": is_curated,
    }
    response = render_page(
        request,
        "shop/pages/category.html",
        context,
        partial="more" if is_more else "fragment",
    )
    if wants_fragment(request):
        header = "HX-Replace-Url" if is_more else "HX-Push-Url"
        response[header] = url(selected=selected, page=page)
    return response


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
    path: str, *, selected: Mapping[str, Sequence[str]], sort: str, page: int = 1
) -> str:
    """Return path with the query of that selection, leaving out the defaults."""
    query = QueryDict(mutable=True)
    for key, values in selected.items():
        query.setlist(key, values)
    if sort != DEFAULT_SORT:
        query["sort"] = sort
    if page > 1:
        query["page"] = str(page)
    return f"{path}?{query.urlencode()}" if query else path
