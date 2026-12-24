from collections.abc import Container, Mapping, Sequence
from functools import partial
from typing import Any
from urllib.parse import parse_qs

from django.db.models import Case, QuerySet, Value, When
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    QueryDict,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode

from analytics.conversions import Conversion
from analytics.events import Event, page_events, track
from analytics.pixels import page_conversion, split_url
from catalog.models import (
    Category,
    Collection,
    CollectionGroup,
    Product,
    SlugRedirect,
)
from catalog.selectors import DEFAULT_SORT, FEATURED, SORTS, list_products
from common.htmx import fragment_target, redirect_page, render_page, wants_fragment
from common.requests import MIN_QUERY_LENGTH, read_page, read_query
from common.seo import moved_permanently, structured_data
from discovery.selectors import (
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    Page,
    ProductList,
    SearchAnswer,
    SearchStep,
    get_final_page,
    get_first_categories,
    get_home_links,
    get_menu,
    get_next_pages,
    get_page_list,
    get_page_url,
    get_product_list,
    get_quick_links,
    get_whole_subject,
    holds_words,
    list_group_sections,
    list_nearest_products,
    list_parent_pages,
    read_search,
    suggest,
)
from shop import markup
from suppliers.selectors import (
    annotate_sold_out,
)

PAGE_SIZE = 24
MAX_RESTORED_PAGES = 10
BAR_FILTERS = 5
GRID_TARGET = "ul#grid"
LISTING_TEMPLATE = "shop/partials/listing.html"
CONTROL_KEYS = ("q", "all", "sort", "page")
OTHER_SORT_LABELS = {
    "newest": "Newest",
    "price": "Price, low to high",
    "-price": "Price, high to low",
}
SORT_LABELS = {DEFAULT_SORT: "Featured", **OTHER_SORT_LABELS}
COLLECTION_SORTS = {**SORTS, DEFAULT_SORT: ("position", *FEATURED)}
SEARCH_SORT_LABELS = {SEARCH_DEFAULT_SORT: "Best match", **OTHER_SORT_LABELS}


def category(request: HttpRequest, slug: str | None = None) -> HttpResponse:
    """Render the pieces of a category, or all pieces without a slug.

    Reads ?sort=, ?page=, the filters, and ?q= on a page that a search opened. A full
    page n contains pages 1 to n, up to MAX_RESTORED_PAGES. htmx receives the listing
    fragment, or only page n's cards when it targets the grid. A former slug redirects
    permanently to the current one.

    Raises:
        Http404: when no active category has or had the slug.
    """
    category = None
    if slug:
        category = (
            Category.objects.filter(slug=slug, is_active=True)
            .select_related("parent", "link_attribute")
            .first()
        )
        if category is None:
            return _moved_category(request, slug=slug)
    context = _page_context(request, page=category, sorts=SORTS)
    if context["is_more"]:
        return _render_listing(request, "shop/pages/listing.html", context)
    is_curated = (
        category is not None
        and category.parent_id is None
        and not context["is_filtered"]
        and context["sort"] == DEFAULT_SORT
    )
    lead = None
    if category is not None and is_curated:
        pieces = annotate_sold_out(products=list_products(category=category))
        lead = pieces.filter(pk=category.lead_product_id, is_sold_out=False).first()
    context |= {"category": category, "is_curated": is_curated, "lead": lead}
    return _render_listing(request, "shop/pages/listing.html", context)


def collection(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the pieces of a published collection, the pinned ones first.

    Query parameters and htmx fragments are those of category. A collection that leads
    elsewhere, or whose pieces stand on an index page, redirects there.

    Raises:
        Http404: when no published collection has the slug.
    """
    collection = get_object_or_404(
        Collection.objects.select_related(
            "group__attribute",
            "link_attribute",
            "opens_category",
            "opens_collection",
            "parent__group",
            "theme",
        ),
        slug=slug,
        is_published=True,
    )
    if get_final_page(page=collection) is not collection:
        return redirect(get_page_url(page=collection))
    group = CollectionGroup.objects.filter(listed_collection=collection).first()
    if group is not None:
        return redirect(get_page_url(page=group))
    context = _page_context(request, page=collection, sorts=COLLECTION_SORTS)
    return _render_listing(request, "shop/pages/listing.html", context)


def collection_group(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the index page of a group of collections, such as By subject.

    The pieces of the collection that the group lists follow the links; for these,
    query parameters and htmx fragments are those of category. A group that lists none
    has no fragments, and htmx opens its page.

    Raises:
        Http404: when no group has the slug.
    """
    group = get_object_or_404(
        CollectionGroup.objects.select_related("listed_collection"), slug=slug
    )
    if group.listed_collection is None and wants_fragment(request):
        return redirect_page(request, get_page_url(page=group))
    context: dict[str, Any] = {"is_more": False}
    if group.listed_collection is not None:
        context = _page_context(request, page=group, sorts=COLLECTION_SORTS)
    context |= _heading(page=group)
    if not wants_fragment(request):
        context["sections"] = list_group_sections(group=group)
    return _render_listing(request, "shop/pages/collection_group.html", context)


def search(request: HttpRequest) -> HttpResponse:
    """Open the page that answers ?q=, or render the pieces that hold its words.

    A price or a size among the words becomes a filter. ?all= lists the pieces without
    opening a page or correcting the spelling. Other query parameters and the htmx
    fragments are those of category. A query shorter than MIN_QUERY_LENGTH redirects to
    all pieces.
    """
    query = read_query(request)
    if len(query) < MIN_QUERY_LENGTH:
        return redirect_page(request, "shop:catalog")
    is_literal = "all" in request.GET
    answer = read_search(query=query, is_literal=is_literal)
    if answer.target is not None and not is_literal:
        url = answer.target.url
        glue = "&" if "?" in url else "?"
        return redirect_page(request, f"{url}{glue}{urlencode({'q': query})}")
    if answer.step == SearchStep.NOTHING and answer.help is not None:
        return redirect_page(request, answer.help.url)
    if answer.measures and answer.text:
        filters = {"q": answer.text, **answer.measures}
        if is_literal:
            filters["all"] = ["1"]
        return redirect_page(
            request, f"{request.path}?{urlencode(filters, doseq=True)}"
        )
    products = answer.products
    context = _listing(
        request,
        listing=get_product_list(
            products=products,
            selected=_read_filters(request),
            categories=get_first_categories(),
            is_counted=not _wants_more(request),
        ),
        page=None,
        sorts=SEARCH_SORTS,
        labels=SEARCH_SORT_LABELS,
        kept={"q": query} | ({"all": "1"} if is_literal else {}),
    )
    context |= {
        "title": f"Results for “{answer.read_as or query}”",
        "query": query,
        "answer": answer,
    }
    if not wants_fragment(request):
        context |= _search_reports(request, answer=answer, total=context["total"])
        if not context["total"] and not context["is_filtered"]:
            context["title"] = f"Nothing matches “{query}”"
            context["menu"] = get_menu()
            context["entries"] = get_home_links(menu=context["menu"]).entries
            context["nearest_pages"] = [target.link for target in answer.nearest]
            context["nearest_products"] = list_nearest_products(targets=answer.nearest)
    return _render_listing(request, "shop/pages/search.html", context)


def search_suggestions(request: HttpRequest) -> HttpResponse:
    """Render the header search panel's results for ?q=, for htmx.

    The results are empty when the query is shorter than MIN_QUERY_LENGTH. A plain
    request redirects to the search page.
    """
    query = read_query(request)
    if not wants_fragment(request):
        return redirect(f"{reverse('shop:search')}?{urlencode({'q': query})}")
    found = suggest(query=query) if len(query) >= MIN_QUERY_LENGTH else None
    return render(
        request,
        "shop/partials/search_panel.html#results",
        {"query": query, "found": found},
    )


def _moved_category(request: HttpRequest, *, slug: str) -> HttpResponse:
    """Redirect permanently from a category's former slug to its current one.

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
    return moved_permanently(
        request, reverse("shop:category", args=[moved.category.slug])
    )


def _page_context(
    request: HttpRequest, *, page: Page | None, sorts: Mapping[str, Sequence[Any]]
) -> dict[str, Any]:
    """Return the context of a page of pieces: its heading, its links and its list."""
    listing = get_page_list(
        page=page,
        selected=_read_filters(request),
        is_counted=not _wants_more(request),
    )
    searched = _read_searched(request, page=page)
    context = _listing(
        request,
        listing=listing,
        page=page,
        sorts=sorts,
        labels=SORT_LABELS,
        kept={"q": searched.query} if searched else {},
        first_words=searched.telling if searched else [],
    )
    if context["is_more"]:
        return context
    context |= _heading(page=page)
    if searched is not None:
        context["searched"] = {
            "query": searched.query,
            "read_as": searched.read_as,
            "misspelt": searched.misspelt,
            "total": searched.products.count(),
            "also": searched.also,
        }
        if not wants_fragment(request):
            context |= _search_reports(request, answer=searched, total=context["total"])
    return context


def _heading(*, page: Page | None) -> dict[str, Any]:
    """Return a page's title, breadcrumb and its own photo, if it has one.

    trail holds the name and the address of every page over it, below the home page.
    """
    parents = list_parent_pages(page=page) if page is not None else []
    trail = [(row.name, get_page_url(page=row)) for row in parents]
    if page is None:
        title = "All pieces"
        own = ("All pieces", reverse("shop:catalog"))
    else:
        title = page.seo_title or page.name
        own = (page.name, get_page_url(page=page))
    has_photo = isinstance(page, Category | Collection) and page.image
    return {
        "page": page,
        "title": title,
        "trail": trail,
        "section_url": trail[0][1] if trail else own[1],
        "banner": page if has_photo else None,
        "structured_data": structured_data(markup.breadcrumbs(crumbs=[*trail, own])),
    }


def _read_searched(request: HttpRequest, *, page: Page | None) -> SearchAnswer | None:
    """Return the search that opened a page, or None when ?q= does not lead to it."""
    query = read_query(request)
    if len(query) < MIN_QUERY_LENGTH:
        return None
    answer = read_search(query=query)
    if answer.target is None or answer.target.page != page:
        return None
    return answer


def _search_reports(
    request: HttpRequest, *, answer: SearchAnswer, total: int
) -> dict[str, Any]:
    """Return the context that reports an answered search, without its words."""
    return {
        "conversion": page_conversion(request, Conversion.SEARCH),
        "analytics_events": page_events(
            Event.SEARCH_ANSWERED, step=answer.step, pieces=total
        ),
    }


def _wants_more(request: HttpRequest) -> bool:
    """Return whether htmx asks for the next cards of a grid and nothing else."""
    return fragment_target(request) == GRID_TARGET


def _read_filters(request: HttpRequest) -> dict[str, list[str]]:
    """Return the filters of the query string: the values given for each key."""
    return {
        key: request.GET.getlist(key) for key in request.GET if key not in CONTROL_KEYS
    }


def _listing(
    request: HttpRequest,
    *,
    listing: ProductList,
    page: Page | None,
    sorts: Mapping[str, Sequence[Any]],
    labels: Mapping[str, str],
    kept: Mapping[str, str],
    first_words: Sequence[str] = (),
) -> dict[str, Any]:
    """Sort and page a list from the query string into the context of its grid.

    A request that targets the grid gets only page n; any other gets pages 1 to n, up
    to MAX_RESTORED_PAGES. On a wide screen the first BAR_FILTERS filters stand in a
    bar and the others open together.

    Args:
        labels: The orders to choose from, the default one first.
        kept: Parameters to carry in every grid URL, such as q.
        first_words: Pieces with all of these in their name or description come first
            in the default order.
    """
    default_sort = next(iter(labels))
    sort = request.GET.get("sort", "")
    if sort not in labels:
        sort = default_sort
    is_more = _wants_more(request)
    number = read_page(request, last=max(-(-listing.total // PAGE_SIZE), 1))
    first = number if is_more else 1
    number = number if is_more else min(number, MAX_RESTORED_PAGES)
    shown = min(number * PAGE_SIZE, listing.total)
    ordering = list(sorts[sort])
    if first_words and sort == default_sort:
        holding = holds_words(words=first_words)
        ordering.insert(0, Case(When(holding, then=Value(0)), default=Value(1)))
    products: QuerySet[Product] = annotate_sold_out(products=listing.products)
    url = partial(
        _listing_url, request.path, sort=sort, default_sort=default_sort, kept=kept
    )
    context = {
        "products": products.order_by("is_sold_out", *ordering)[
            (first - 1) * PAGE_SIZE : shown
        ],
        "total": listing.total,
        "shown": shown,
        "has_pager": listing.total > PAGE_SIZE,
        "next_url": (
            url(selected=listing.selected, page=number + 1)
            if shown < listing.total
            else ""
        ),
        "is_filtered": bool(listing.selected),
        "is_more": is_more,
        "url": url(selected=listing.selected, page=number),
        "filter_keys": listing.labels.keys(),
    }
    if is_more:
        return context
    links = get_quick_links(page=page, listing=listing)
    return context | {
        "kept": kept,
        "unfiltered_total": len(listing.pieces),
        "sort": sort,
        "sorts": labels,
        "bar_facets": listing.facets[:BAR_FILTERS],
        "more_facets": listing.facets[BAR_FILTERS:],
        "stock": listing.stock,
        "chips": _chips(listing=listing, url=url),
        "clear_url": url(selected={}),
        "removed": listing.removed,
        "quick_links": {
            "first": [_quick_link(link, url=url) for link in links.first],
            "others": [_quick_link(link, url=url) for link in links.others],
            "more_label": links.more_label,
        },
        "whole_subject": get_whole_subject(page=page, listing=listing),
        "wider_lists": [
            {
                "label": ", ".join(row.labels),
                "total": row.total,
                "url": url(selected=row.selected),
            }
            for row in listing.wider
        ],
        "next_sections": get_next_pages(page=page, listing=listing),
    }


def _quick_link(link: Any, *, url: Any) -> dict[str, Any]:
    """Return a picture link with its address, which keeps the order of the list.

    is_filter tells one that sets a filter on the page from one that opens another.
    """
    return {
        "name": link.name,
        "photo": link.photo,
        "url": link.url or url(selected=link.selected),
        "is_filter": not link.url,
    }


def _chips(*, listing: ProductList, url: Any) -> list[dict[str, str]]:
    """Return the choices in effect, each with the address of the list without it."""
    return [
        {
            "label": (
                option.label
                if facet is listing.stock
                else f"{facet.label}: {option.label}"
            ),
            "url": url(
                selected={
                    **listing.selected,
                    facet.key: [
                        value
                        for value in listing.selected[facet.key]
                        if value != option.value
                    ],
                }
            ),
        }
        for facet in listing.selected_facets
        for option in facet.selected_options
    ]


def _render_listing(
    request: HttpRequest, template_name: str, context: dict[str, Any]
) -> HttpResponse:
    """Render a grid page, or for htmx its listing or next cards with a URL header."""
    partial_name = "more" if context["is_more"] else "fragment"
    if not wants_fragment(request):
        return render_page(request, template_name, context, partial=partial_name)
    response = render_page(request, LISTING_TEMPLATE, context, partial=partial_name)
    header = "HX-Replace-Url" if context["is_more"] else "HX-Push-Url"
    response[header] = context["url"]
    keys = context["filter_keys"]
    for key in _changed_filters(request, url=context["url"], keys=keys):
        track(response, Event.LIST_FILTERED, filter=key, pieces=context["total"])
    return response


def _changed_filters(
    request: HttpRequest, *, url: str, keys: Container[str]
) -> list[str]:
    """Return the filters among keys that differ between the page before and url."""
    before, after = (
        {
            key: set(values)
            for key, values in parse_qs(split_url(address).query).items()
            if key in keys
        }
        for address in (request.headers.get("HX-Current-URL", ""), url)
    )
    return sorted(key for key in before | after if before.get(key) != after.get(key))


def _listing_url(
    path: str,
    *,
    selected: Mapping[str, Sequence[str]],
    sort: str,
    default_sort: str,
    kept: Mapping[str, str],
    page: int = 1,
) -> str:
    """Return path with the selection as its query string, omitting defaults."""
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
