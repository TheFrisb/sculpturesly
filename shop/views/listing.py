from collections import Counter
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import replace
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
from django.shortcuts import redirect, render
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
)
from catalog.selectors import DEFAULT_SORT, FEATURED, SORTS, list_products
from common.htmx import fragment_target, redirect_page, render_page, wants_fragment
from common.requests import MIN_QUERY_LENGTH, read_id, read_page, read_query
from common.seo import absolute_url, moved_permanently
from common.slugs import find_by_slug, get_present_slugs
from content.prose import split_headings, to_html
from content.selectors import list_posts
from discovery.selectors import (
    CATEGORY_KEY,
    COLOUR_KEY,
    RANGE_FIELDS,
    SEARCH_DEFAULT_SORT,
    SEARCH_SORTS,
    SUBJECT_KEY,
    Page,
    ProductList,
    QuickLink,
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
    read_typed,
    suggest,
)
from shop import markup
from shop.journal import FoundStories, find_stories, list_foot_stories
from shop.picture_row import get_picture_row
from suppliers.selectors import annotate_sold_out, count_in_stock

PAGE_SIZE = 24
MAX_RESTORED_PAGES = 10
GRID_TARGET = "ul#grid"
LISTING_TEMPLATE = "shop/partials/listing.html"
CONTROL_KEYS = frozenset({"q", "all", "sort", "page", "from"}).union(
    *RANGE_FIELDS.values()
)
FORMER_VALUES = {"style": {"murano-style": "art-glass"}}
PLACE_HEADER = "X-List-Place"
PLACES = frozenset({"picture", "column", "box", "sheet", "chip", "list"})
OTHER_SORT_LABELS = {
    "newest": "Newest",
    "price": "Lowest price",
    "-price": "Highest price",
}
SORT_LABELS = {DEFAULT_SORT: "Featured", **OTHER_SORT_LABELS}
COLLECTION_SORTS = {**SORTS, DEFAULT_SORT: ("position", *FEATURED)}
SEARCH_SORT_LABELS = {SEARCH_DEFAULT_SORT: "Best match", **OTHER_SORT_LABELS}


def category(request: HttpRequest, slug: str | None = None) -> HttpResponse:
    """Render the pieces of a category, or all pieces without a slug.

    Reads ?sort=, ?page=, ?from=, the filters, and ?q= on a page that a search opened.
    Page n holds its own pieces, and with ?from= those from that page to n, up to
    MAX_RESTORED_PAGES of them. htmx receives the listing fragment, or only page n's
    cards when it targets the grid. A former slug redirects permanently to the current
    one.

    Raises:
        Http404: when no active category has or had the slug.
    """
    category = None
    if slug:
        category = _find_page(
            rows=Category.objects.filter(is_active=True).select_related(
                "parent", "link_attribute"
            ),
            slug=slug,
        )
        if category.slug != slug:
            return moved_permanently(request, get_page_url(page=category))
    context = _page_context(request, page=category, sorts=SORTS)
    if context["is_more"]:
        return _render_listing(request, "shop/pages/listing.html", context)
    is_curated = (
        category is not None
        and category.parent_id is None
        and not context["is_filtered"]
        and context["sort"] == DEFAULT_SORT
        and context["shown_from"] == 1
    )
    lead = None
    if category is not None and is_curated and category.lead_product_id is not None:
        pieces = annotate_sold_out(products=list_products(category=category))
        lead = pieces.filter(pk=category.lead_product_id, is_sold_out=False).first()
    context |= {"category": category, "is_curated": is_curated, "lead": lead}
    return _render_listing(request, "shop/pages/listing.html", context)


def collection(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the pieces of a published collection, the pinned ones first.

    Query parameters and htmx fragments are those of category. A collection that leads
    elsewhere, or whose pieces stand on an index page, redirects there permanently, and
    so does a former slug to the collection's present page.

    Raises:
        Http404: when no published collection has or had the slug.
    """
    collections = (
        Collection.objects.filter(is_published=True)
        .select_related("group__attribute", "opens_category", "opens_collection")
        .prefetch_related("link_attribute", "parent__group", "theme")
    )
    collection = _find_page(rows=collections, slug=slug)
    url = _get_present_url(collection=collection)
    if url != request.path:
        return moved_permanently(request, url)
    context = _page_context(request, page=collection, sorts=COLLECTION_SORTS)
    return _render_listing(request, "shop/pages/listing.html", context)


def collection_group(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the index page of a group of collections, such as By subject.

    A group that lists a collection shows its pieces under pictures of the others; for
    these, query parameters and htmx fragments are those of category. A group that lists
    none shows links only. It has no fragments, and htmx opens its page. A former slug
    redirects permanently to the current one.

    Raises:
        Http404: when no group has or had the slug.
    """
    group = _find_page(
        rows=CollectionGroup.objects.select_related("listed_collection"), slug=slug
    )
    if group.slug != slug:
        return moved_permanently(request, get_page_url(page=group))
    if group.listed_collection is not None:
        context = _page_context(request, page=group, sorts=COLLECTION_SORTS)
        return _render_listing(request, "shop/pages/listing.html", context)
    if wants_fragment(request):
        return redirect_page(request, get_page_url(page=group))
    context = _heading(page=group) | {"sections": list_group_sections(group=group)}
    return render(request, "shop/pages/collection_group.html", context)


def search(request: HttpRequest) -> HttpResponse:
    """Open the page that answers ?q=, or render the pieces and stories with its words.

    A price or a size among the words becomes a filter, and the filters go along to the
    page. They stay among the words where the search finds other pieces without them.
    ?all= lists the pieces without opening a page or correcting the spelling, and so
    does a search whose words the title or the answer of a story has.
    Other query parameters and the htmx fragments are those of category. A query shorter
    than MIN_QUERY_LENGTH redirects to all pieces.
    """
    query = read_query(request)
    if len(query) < MIN_QUERY_LENGTH:
        return redirect_page(request, "shop:catalog")
    is_literal = "all" in request.GET
    answer = read_search(query=query, is_literal=is_literal)
    found = FoundStories(stories=[], words=query)
    is_shown = is_literal or answer.target is None or answer.misspelt
    if is_shown and not _wants_more(request):
        found = find_stories(query=query, read_as=answer.read_as)
    if answer.misspelt and found.is_about and found.words == query:
        answer = read_search(query=query, is_literal=True)
    selected, typed = _read_filters(request)
    if answer.target is not None and not is_literal:
        filters = answer.target.selected | selected
        url = replace(answer.target, selected=filters).url
        glue = "&" if "?" in url else "?"
        return redirect_page(request, f"{url}{glue}{urlencode({'q': query})}")
    is_answered = answer.step != SearchStep.NOTHING or found.is_about
    if answer.help is not None and not is_answered:
        return redirect_page(request, answer.help.url)
    if answer.measures and answer.text and answer.is_separable:
        filters = {"q": answer.text, **answer.measures}
        if is_literal:
            filters["all"] = ["1"]
        return redirect_page(
            request, f"{request.path}?{urlencode(filters, doseq=True)}"
        )
    context = _listing(
        request,
        listing=get_product_list(
            products=answer.products,
            selected=selected,
            categories=get_first_categories(),
            typed=typed,
            is_counted=not _wants_more(request),
        ),
        page=None,
        sorts=SEARCH_SORTS,
        labels=SEARCH_SORT_LABELS,
        kept={"q": query} | ({"all": "1"} if is_literal else {}),
        is_search=True,
    )
    is_led = found.is_about or context["is_empty"]
    context |= {
        "title": f"Results for “{answer.read_as or query}”",
        "query": query,
        "answer": answer,
        "first_stories": found.stories if is_led else [],
        "stories": found.stories if context["is_plain"] and not is_led else [],
    }
    if not wants_fragment(request):
        context |= _search_reports(request, answer=answer, context=context)
        if context["is_empty"]:
            if not found.stories:
                context["title"] = f"Nothing matches “{query}”"
                context["has_journal"] = list_posts().exists()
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
    context: dict[str, Any] = {"query": query, "found": None}
    if len(query) >= MIN_QUERY_LENGTH:
        found = suggest(query=query)
        journal = find_stories(query=query, read_as=found.read_as, is_typing=True)
        is_spelt_right = bool(found.misspelt) and journal.words == query
        context |= {
            "found": found,
            "journal": journal,
            "is_led": bool(journal.stories) and (found.is_nearest or is_spelt_right),
        }
    return render(request, "shop/partials/search_panel.html#results", context)


def _find_page[T: Page](*, rows: QuerySet[T], slug: str) -> T:
    """Return the page of pieces among rows that has a slug, or had it before.

    Raises:
        Http404: when there is none.
    """
    page = find_by_slug(rows=rows, slug=slug)
    if page is None:
        raise Http404
    return page


def _get_present_url(*, collection: Collection) -> str:
    """Return the address where the pieces of a collection stand today."""
    if get_final_page(page=collection) is not collection:
        return get_page_url(page=collection)
    group = CollectionGroup.objects.filter(listed_collection=collection).first()
    return get_page_url(page=group or collection)


def _page_context(
    request: HttpRequest, *, page: Page | None, sorts: Mapping[str, Sequence[Any]]
) -> dict[str, Any]:
    """Return the context of a page of pieces: its heading, its links and its list."""
    selected, typed = _read_filters(request)
    listing = get_page_list(
        page=page,
        selected=selected,
        typed=typed,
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
    is_first_view = context["is_plain"] and not wants_fragment(request)
    context |= _heading(
        page=page, products=list(context["products"]) if is_first_view else []
    )
    context["stories"] = list_foot_stories(page=page) if context["is_plain"] else []
    if context["is_plain"] and isinstance(page, Category | Collection):
        opening, questions = split_headings(page.long_text)
        context["long_text"] = {
            "opening": to_html(opening),
            "questions": [
                {"title": title, "answer": to_html(text)} for title, text in questions
            ],
        }
    if searched is not None:
        context["searched"] = {
            "query": searched.query,
            "read_as": searched.read_as,
            "misspelt": searched.misspelt,
            "total": count_in_stock(products=searched.products),
            "also": searched.also,
        }
        if not wants_fragment(request):
            context |= _search_reports(request, answer=searched, context=context)
    return context


def _heading(*, page: Page | None, products: Sequence[Product] = ()) -> dict[str, Any]:
    """Return a page's title, breadcrumb and its own photo, if it has one.

    trail holds the name and the address of every page over it, below the home page, and
    current the name of the page itself.

    Args:
        products: The pieces the page shows before anything is filtered, sorted or
            paged, for its structured data.
    """
    parents = list_parent_pages(page=page) if page is not None else []
    trail = [(row.name, get_page_url(page=row)) for row in parents]
    if page is None:
        title = "All pieces"
        own = ("All pieces", reverse("shop:catalog"))
    else:
        title = page.seo_title or page.name
        own = (page.name, get_page_url(page=page))
    photo = page.picture if isinstance(page, Category | Collection) else None
    return {
        "page": page,
        "title": title,
        "trail": trail,
        "current": own[0],
        "section_url": trail[0][1] if trail else own[1],
        "page_photo": photo,
        "structured_data": markup.list_data(
            name=own[0],
            path=own[1],
            description=page.description if page is not None else "",
            trail=trail,
            products=products,
        ),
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
    request: HttpRequest, *, answer: SearchAnswer, context: Mapping[str, Any]
) -> dict[str, Any]:
    """Return the context that reports an answered search, without its words.

    Args:
        context: That of the page: its total of pieces and the stories it shows.
    """
    stories = [*context.get("first_stories", []), *context["stories"]]
    return {
        "conversion": page_conversion(request, Conversion.SEARCH),
        "analytics_events": page_events(
            Event.SEARCH_ANSWERED,
            step=answer.step,
            pieces=context["total"],
            stories=len(stories),
        ),
    }


def _wants_more(request: HttpRequest) -> bool:
    """Return whether htmx asks for the next cards of a grid and nothing else."""
    return fragment_target(request) == GRID_TARGET


def _read_filters(request: HttpRequest) -> tuple[dict[str, list[str]], set[str]]:
    """Return the filters of the query string, and the keys whose ends were typed.

    The filters are the values given for each key, a former slug of a category or of one
    of FORMER_VALUES as the present one. What somebody typed in the fields From and To
    counts before the ranges of the same filter.
    """
    selected = {
        key: request.GET.getlist(key) for key in request.GET if key not in CONTROL_KEYS
    }
    if CATEGORY_KEY in selected:
        selected[CATEGORY_KEY] = get_present_slugs(
            model=Category, slugs=selected[CATEGORY_KEY]
        )
    for key, present in FORMER_VALUES.items():
        if key in selected:
            values = [present.get(value, value) for value in selected[key]]
            selected[key] = list(dict.fromkeys(values))
    typed = set()
    for key, (low, high) in RANGE_FIELDS.items():
        option = read_typed(
            low=request.GET.get(low, ""), high=request.GET.get(high, "")
        )
        if option:
            selected[key] = [option]
            typed.add(key)
    return selected, typed


def _listing(
    request: HttpRequest,
    *,
    listing: ProductList,
    page: Page | None,
    sorts: Mapping[str, Sequence[Any]],
    labels: Mapping[str, str],
    kept: Mapping[str, str],
    first_words: Sequence[str] = (),
    is_search: bool = False,
) -> dict[str, Any]:
    """Sort and page a list from the query string into the context of its grid.

    In the shop's own order the ids of the page are known from counting, so that only
    these products are read; any other order is sorted by the database.

    The pieces in stock come first in every order, and the sold-out ones that fit follow
    them. A request that targets the grid gets only page n; any other gets pages 1 to n,
    up to MAX_RESTORED_PAGES. sold_out_from is the place of the first sold-out piece
    among the cards of the answer, or None when it holds none.

    Args:
        labels: The orders to choose from, the default one first.
        kept: Parameters to carry in every grid URL, such as q.
        first_words: Pieces with all of these in their name or description come first
            in the default order.
        is_search: Whether the list holds the results of a search.
    """
    default_sort = next(iter(labels))
    sort = request.GET.get("sort", "")
    if sort not in labels:
        sort = default_sort
    is_more = _wants_more(request)
    everything = listing.total + listing.sold_out
    number = read_page(request, last=max(-(-everything // PAGE_SIZE), 1))
    opened = min(max(read_id(request, "from") or number, 1), number)
    first = number if is_more else opened
    number = number if is_more else min(number, opened + MAX_RESTORED_PAGES - 1)
    start = (first - 1) * PAGE_SIZE
    shown = min(number * PAGE_SIZE, everything)
    ordering = list(sorts[sort])
    if first_words and sort == default_sort:
        holding = holds_words(words=first_words)
        ordering.insert(0, Case(When(holding, then=Value(0)), default=Value(1)))
    products: QuerySet[Product] = annotate_sold_out(products=listing.products)
    rows = products.order_by("is_sold_out", *ordering)
    if listing.fitting and ordering == list(FEATURED):
        rows = rows.filter(pk__in=listing.fitting[start:shown])
    else:
        rows = rows[start:shown]
    url = partial(
        _listing_url, request.path, sort=sort, default_sort=default_sort, kept=kept
    )
    is_whole = sort == default_sort and not listing.selected and not kept
    is_own_page = is_whole and opened == number
    context = {
        "products": rows,
        "total": listing.total,
        "sold_out": listing.sold_out,
        "shown": shown,
        "shown_from": (opened - 1) * PAGE_SIZE + 1,
        "everything": everything,
        "sold_out_shown": max(shown - listing.total, 0),
        "sold_out_from": (
            listing.total - start if start <= listing.total < shown else None
        ),
        "next_url": (
            url(selected=listing.selected, page=number + 1)
            if shown < everything
            else ""
        ),
        "more_url": url(selected=listing.selected, page=number + 1, first=opened),
        "first_url": url(selected=listing.selected),
        "is_whole": is_whole,
        "canonical": absolute_url(
            url(selected={}, page=number) if is_own_page else request.path
        ),
        "is_filtered": bool(listing.selected),
        "is_empty": not everything and not listing.selected,
        "is_more": is_more,
        "page_number": number if opened == number else 1,
        "is_plain": number == 1 and sort == default_sort and not listing.selected,
        "url": url(selected=listing.selected, page=number, first=opened),
        "filter_keys": listing.labels.keys(),
    }
    if is_more:
        return context
    menu = None if wants_fragment(request) else get_menu()
    links = get_quick_links(page=page, listing=listing, is_search=is_search)
    whole_subject = get_whole_subject(page=page, listing=listing)
    is_subject_chosen = SUBJECT_KEY in listing.selected
    if menu is not None:
        context["menu"] = menu
    return context | {
        "kept": kept,
        "sort": sort,
        "sorts": labels,
        "sort_label": labels[sort],
        "is_sorted": sort != default_sort,
        "facets": listing.facets,
        "chips": _chips(listing=listing, url=url),
        "clear_url": url(selected={}),
        "removed": listing.removed,
        "picture_row": get_picture_row(
            links=links,
            get_url=partial(_get_picture_url, url=url, sort=sort, default=default_sort),
        ),
        "own_subject": None if is_subject_chosen else whole_subject,
        "whole_subject": whole_subject if is_subject_chosen else None,
        "wider_lists": [
            {
                "key": row.key,
                "removed": [f"“{name}”" for name in row.removed],
                "total": row.total,
                "url": url(selected=row.selected),
            }
            for row in listing.wider
        ],
        "next_sections": get_next_pages(page=page, listing=listing, menu=menu),
    }


def _get_picture_url(
    link: QuickLink, *, url: Callable[..., str], sort: str, default: str
) -> str:
    """Return the address of a picture over the pieces, which keeps their order."""
    if not link.url:
        return url(selected=link.selected)
    if sort == default:
        return link.url
    return f"{link.url}{'&' if '?' in link.url else '?'}{urlencode({'sort': sort})}"


def _chips(*, listing: ProductList, url: Callable[..., str]) -> list[dict[str, str]]:
    """Return the choices in effect, each with the address of the list without it.

    A choice goes by its own name. Two that read alike, as Women the category and Women
    the subject, carry the name of their filter as well.
    """
    chosen = [
        (facet, option)
        for facet in listing.selected_facets
        for option in facet.selected_options
    ]
    names = Counter(option.name for _, option in chosen)
    subjects = listing.labels.get(SUBJECT_KEY, {})
    chips = []
    for facet, option in chosen:
        name = option.name
        full = name if name.startswith(facet.label) else f"{facet.label}: {name}"
        is_alike = names[name] > 1 or (
            facet.key == CATEGORY_KEY and subjects.get(option.value) == name
        )
        left = [row for row in listing.selected[facet.key] if row != option.value]
        chips.append(
            {
                "slug": f"{facet.key}-{option.value}",
                "name": full if is_alike else name,
                "full_name": full,
                "colour": option.value if facet.key == COLOUR_KEY else "",
                "url": url(selected={**listing.selected, facet.key: left}),
            }
        )
    return chips


def _render_listing(
    request: HttpRequest, template_name: str, context: dict[str, Any]
) -> HttpResponse:
    """Render a grid page, or for htmx its listing or next cards with a URL header.

    A page that holds only the pieces of page n says so in its title. A changed filter
    is reported with the place on the page where it was changed, which
    the browser names in PLACE_HEADER.
    """
    partial_name = "more" if context["is_more"] else "fragment"
    if not context["is_more"] and context["page_number"] > 1:
        context["title"] = f"{context['title']}, page {context['page_number']}"
    if not wants_fragment(request):
        return render_page(request, template_name, context, partial=partial_name)
    response = render_page(request, LISTING_TEMPLATE, context, partial=partial_name)
    header = "HX-Replace-Url" if context["is_more"] else "HX-Push-Url"
    response[header] = context["url"]
    keys = context["filter_keys"]
    place = request.headers.get(PLACE_HEADER, "")
    for key in _changed_filters(request, url=context["url"], keys=keys):
        track(
            response,
            Event.LIST_FILTERED,
            filter=key,
            pieces=context["total"],
            place=place if place in PLACES else "",
        )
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
    first: int | None = None,
) -> str:
    """Return path with the selection as its query string, omitting defaults.

    Args:
        first: The page that the list starts from, when it holds more than page.
    """
    query = QueryDict(mutable=True)
    for key, value in kept.items():
        query[key] = value
    for key, values in selected.items():
        query.setlist(key, values)
    if sort != default_sort:
        query["sort"] = sort
    if page > 1:
        query["page"] = str(page)
        if first is not None and first < page:
            query["from"] = str(first)
    return f"{path}?{query.urlencode()}" if query else path
