from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from django.contrib.postgres.expressions import ArraySubquery
from django.db.models import Count, Exists, OuterRef, Q, prefetch_related_objects

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    CollectionProduct,
    ProductAttributeValue,
)
from catalog.selectors import (
    get_active_category_path,
    get_category_branch_ids,
    get_value_collections,
    list_products,
    read_category_children,
)
from discovery.selectors.filters import (
    CATEGORY_KEY,
    FACET_MIN_PRODUCTS,
    KIND_KEY,
    OPTION_MIN_PRODUCTS,
    STYLE_KEY,
    Piece,
    ProductList,
    get_choice_condition,
    get_option_noun,
    is_rest,
)
from discovery.selectors.menu import Menu
from discovery.selectors.pages import (
    SUBJECT_KEY,
    LinkSection,
    Page,
    PageLink,
    Photo,
    add_filters,
    get_all_label,
    get_collection_condition,
    get_final_page,
    get_more_label,
    get_opened_filters,
    get_page_link,
    get_page_photo,
    get_page_url,
    get_product_photos,
    is_subject_page,
    list_open_collections,
    list_theme_links,
    list_theme_pages,
    read_group_sections,
)
from discovery.selectors.ranges import PRICE_KEY, get_overlap
from shipping.selectors import list_parcel_variants
from suppliers.selectors import annotate_sold_out

MOST_PICTURES = 11
MIN_PICTURES = 2
PICTURE_MIN_PIECES = 5
PICTURE_MAX_SHARE = 0.7
ROW_MIN_SHARE = 0.33
LEADING_MIN_SHARE = 0.05
PARTLY_FILED = {"women": "women", "men-couples": "men"}
OTHER_FORMS = 4
NEIGHBOURS = 8
MAIN_SUBJECT_SHARE = 0.9
PAGE_KEYS = frozenset({CATEGORY_KEY, KIND_KEY, SUBJECT_KEY})

type Selected = dict[str, list[str]]


@dataclass(frozen=True, slots=True)
class QuickLink:
    """A picture over the pieces of a page: a part of them, or a page beside it.

    It opens url, or without one sets selected as the filters of the page. slug tells it
    from the others in its row. total counts the pieces in stock behind it, under the
    filters that go along. The one for all of them has no photo.
    """

    slug: str
    name: str
    total: int
    is_current: bool
    photo: Photo | None = None
    url: str = ""
    selected: Selected = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QuickLinks:
    """The row of pictures over the pieces of a page.

    label says what stands in it, for a screen reader. key is the filter that they set,
    empty when they open pages. more counts the parts that have no picture because the
    row is full; the filter holds them.
    """

    label: str
    links: list[QuickLink]
    key: str = ""
    more: int = 0


def get_quick_links(
    *, page: Page | None, listing: ProductList, is_search: bool = False
) -> QuickLinks | None:
    """Return the pictures over the pieces of a page, or None without any.

    They are the parts of the list. A theme has its subcategories, an index page its
    collections and the list of all pieces the themes, each a page of its own. On every
    other page they set one filter: its own link_attribute, or the kind of piece on a
    subcategory and on the page of a subject, and the subcategory where themes are
    mixed. A subcategory with a single kind takes the subject, then the style. The
    values that have a picture hold ROW_MIN_SHARE of the pieces together. A page that
    nothing divides has the pages beside it, itself first.

    The row stays while a visitor filters. The filters in effect go along to another
    page, and a picture that would lead to nothing leaves. A page with too few pieces
    for filters has none that set one.

    Args:
        page: None for all pieces and for the results of a search.
        listing: What get_product_list returned for the page.
        is_search: Whether the list holds the results of a search.
    """
    if page is None and not is_search:
        return _pages_row(
            label="All themes",
            pages=listing.categories,
            page=page,
            listing=listing,
            whole=_whole_link(name="All", key=CATEGORY_KEY, listing=listing),
        )
    if isinstance(page, CollectionGroup):
        sections = read_group_sections(group=page).values()
        listed = page.listed_collection
        return _pages_row(
            label=get_all_label(page=page),
            pages=[row for rows in sections for row in rows],
            page=page,
            listing=listing,
            whole=_whole_link(
                name=listed.name if listed else "All", key=PRICE_KEY, listing=listing
            ),
            is_short=True,
        )
    if isinstance(page, Category) and page.parent_id is None:
        pages = list_theme_pages(theme=page)
        name = _get_whole_name(theme=page, pages=pages, is_own=True)
        return _pages_row(
            label=get_all_label(page=page),
            pages=pages,
            page=page,
            listing=listing,
            whole=_whole_link(name=name, key=CATEGORY_KEY, listing=listing),
        )
    is_long = len(listing.pieces) >= FACET_MIN_PRODUCTS
    for key in _link_keys(page=page) if is_long else []:
        parts = _list_parts(key=key, listing=listing)
        if len(parts) >= MIN_PICTURES:
            return _filter_row(
                name=page.name if page is not None else "Results",
                key=key,
                parts=parts,
                listing=listing,
            )
    return _beside_row(page=page, listing=listing) if page is not None else None


def get_whole_subject(*, page: Page | None, listing: ProductList) -> PageLink | None:
    """Return the link from a category to everything in the shop that shows a subject.

    A category has a part of it only: a dog stands among the animals, and as a bookend
    or a bell elsewhere. The subject is the one that is chosen, or the one that
    PARTLY_FILED gives the category. The other filters go along.

    Its name counts the pieces there: "All 40 horses in the shop", and without "All"
    while other filters are set. None when the page of the subject holds no more pieces
    than this list, or a single one.
    """
    if not isinstance(page, Category):
        return None
    chosen = listing.selected.get(SUBJECT_KEY, [])
    if not chosen and page.slug in PARTLY_FILED:
        chosen = [PARTLY_FILED[page.slug]]
    if len(chosen) != 1:
        return None
    values = AttributeValue.objects.filter(attribute__slug=SUBJECT_KEY, slug=chosen[0])
    subject = next(iter(get_value_collections(values=values).values()), None)
    if subject is None or subject.opens_category_id is not None:
        return None
    filters = {
        key: options
        for key, options in listing.selected.items()
        if key not in (CATEGORY_KEY, SUBJECT_KEY)
    }
    [total] = _count_pages(pages=[(subject, filters)])
    if total <= max(listing.total, 1):
        return None
    label = get_all_label(page=subject)
    name = label.removeprefix("All ")
    counted = f"{total:,} {name}" if filters else f"All {total:,} {name}"
    return PageLink(
        name=f"{counted if name != label else f'{label} ({total:,})'} in the shop",
        url=add_filters(url=get_page_url(page=subject), filters=filters),
        line="",
        photo=None,
    )


def get_next_pages(
    *, page: Page | None, listing: ProductList, menu: Menu | None = None
) -> list[LinkSection]:
    """Return the links that follow the pieces of a page: where to look next.

    On a subcategory they are the kinds of piece in other themes that show the same
    subject, unless a filter is set, and the other subcategories of the theme. On a
    collection they are its neighbours. The links within a theme set the filters of the
    page again, without those of PAGE_KEYS, which say what a page shows.

    Args:
        menu: The menu of the page, whose themes name their subcategories; None to read
            these here, for a fragment without a menu.
    """
    if isinstance(page, Category):
        sections = [] if listing.selected else _other_forms(page=page, listing=listing)
        beside = _theme_neighbours(page=page, menu=menu)
        return [*sections, *_keep_filters(sections=beside, listing=listing)]
    if isinstance(page, Collection):
        beside = _collection_neighbours(collection=page, menu=menu)
        if page.theme_id is None:
            return beside
        return _keep_filters(sections=beside, listing=listing)
    return []


def list_parent_pages(*, page: Page) -> list[Page]:
    """Return the pages over a page in its breadcrumb, the outermost first.

    A subcategory and a collection that stands among subcategories have their theme, a
    narrower collection the wider one, and any other its index page. A collection that
    is an entry of the menu by itself has none. A page that is offline is left out.
    """
    if isinstance(page, Category):
        return list(get_active_category_path(category=page)[:-1])
    if isinstance(page, CollectionGroup) or page.is_in_menu:
        return []
    theme, wider = _online_over(collection=page)
    if theme is not None:
        return [theme]
    if wider is not None:
        return [*list_parent_pages(page=wider), wider]
    return [page.group] if page.group is not None else []


def _online_over(
    *, collection: Collection
) -> tuple[Category | None, Collection | None]:
    """Return the theme and the wider collection of a collection, None when offline."""
    theme, wider = collection.theme, collection.parent
    return (
        theme if theme is not None and theme.is_active else None,
        wider if wider is not None and wider.is_published else None,
    )


def _pages_row(
    *,
    label: str,
    pages: Iterable[Category | Collection],
    page: Page | None,
    listing: ProductList,
    whole: QuickLink | None,
    is_short: bool = False,
) -> QuickLinks | None:
    """Return a row of pages that take the filters of the list along, whole first.

    The page that a visitor is on always stands in it, and another one while a piece
    fits.

    Args:
        is_short: Whether pages go by their short names.
    """
    rows = [(row, get_final_page(page=row)) for row in pages]
    carried = [
        _carry_filters(
            listing=listing, page=page, target=target, own=get_opened_filters(page=row)
        )
        for row, target in rows
    ]
    totals = iter(
        _count_pages(
            pages=[
                (target, filters)
                for (_, target), filters in zip(rows, carried, strict=True)
                if filters is not None and target != page
            ]
        )
    )
    links = [whole] if whole is not None else []
    for (row, target), filters in zip(rows, carried, strict=True):
        if filters is None:
            continue
        total = listing.total if target == page else next(totals)
        if total or target == page:
            links.append(
                QuickLink(
                    slug=row.slug,
                    name=_get_name(page=row, is_short=is_short),
                    total=total,
                    is_current=target == page,
                    photo=get_page_photo(page=row),
                    url=add_filters(url=get_page_url(page=target), filters=filters),
                )
            )
    return QuickLinks(label=label, links=links) if links else None


def _get_name(*, page: Category | Collection, is_short: bool) -> str:
    """Return the name of a page, or its short one where it has one."""
    short = page.short_name if is_short and isinstance(page, Collection) else ""
    return short or page.name


def _whole_link(*, name: str, key: str, listing: ProductList) -> QuickLink:
    """Return the picture for a whole list, which takes off what the others stand for.

    It is the current one while the filter of that key is not set.
    """
    selected = {
        other: options for other, options in listing.selected.items() if other != key
    }
    return QuickLink(
        slug="all",
        name=name,
        total=_count_fitting(listing=listing, selected=selected),
        is_current=key not in listing.selected,
        selected=selected,
    )


def _get_whole_name(
    *, theme: Category, pages: Iterable[Category | Collection], is_own: bool
) -> str:
    """Return the name of the picture for all of a theme, on itself or beside a part.

    A collection that belongs to the theme shows pieces of another one, as Garden
    statues does with sculptures, so "All" would not be true there.
    """
    apart = next(
        (row for row in pages if isinstance(row, Collection) and row.theme == theme),
        None,
    )
    if apart is not None:
        name = apart.short_name or apart.name
        return f"All except {name[0].lower()}{name[1:]}"
    return "All" if is_own else get_all_label(page=theme)


def _filter_row(
    *,
    name: str,
    key: str,
    parts: Sequence[tuple[str, str]],
    listing: ProductList,
) -> QuickLinks:
    """Return a row of pictures that set the values of a filter, one at a time.

    A press on one that is set takes it off. A row holds MOST_PICTURES, the chosen ones
    among them.

    Args:
        name: What the page is called.
        parts: Filter key and value of each picture, from _list_parts.
    """
    beside = _get_beside(key=key, parts=parts, selected=listing.selected)
    counts = {
        other: _count_values(key=other, listing=listing, selected=beside)
        for other in {part[0] for part in parts}
    }
    pressed = [
        (other, value)
        for other, value in parts
        if value in listing.selected.get(other, ())
    ]
    photos = _part_photos(parts=parts, listing=listing)
    links = []
    for part in parts:
        other, value = part
        is_pressed = part in pressed
        left = _take_off(selected=listing.selected, key=other, value=value)
        links.append(
            QuickLink(
                slug=f"{other}-{value}",
                name=listing.labels[other][value],
                total=counts[other][value],
                is_current=is_pressed,
                photo=photos.get(part),
                selected=left if is_pressed else {**beside, other: [value]},
            )
        )
    whole = QuickLink(
        slug="all",
        name="All",
        total=_count_fitting(listing=listing, selected=beside),
        is_current=beside == listing.selected,
        selected=beside,
    )
    links = [link for link in links if link.total or link.is_current]
    shown = links
    if len(links) >= MOST_PICTURES:
        room = MOST_PICTURES - 2 - len(pressed)
        waiting = [link.slug for link in links if not link.is_current]
        left_out = set(waiting[max(room, 0) :])
        shown = [link for link in links if link.slug not in left_out]
    return QuickLinks(
        label=f"{name}: {get_option_noun(key=key)}",
        links=[whole, *shown] if whole.total or whole.is_current else shown,
        key=key,
        more=len(links) - len(shown),
    )


def _take_off(*, selected: Selected, key: str, value: str) -> Selected:
    """Return the filters in effect without one value of a filter."""
    left = {
        other: [row for row in options if (other, row) != (key, value)]
        for other, options in selected.items()
    }
    return {other: options for other, options in left.items() if options}


def _get_beside(
    *, key: str, parts: Iterable[tuple[str, str]], selected: Selected
) -> Selected:
    """Return the filters in effect without what a row of pictures sets.

    That is its own filter, and of another one only the values that have a picture.
    """
    beside = {}
    for other, options in selected.items():
        pictured = {value for name, value in parts if name == other}
        left = [value for value in options if other != key and value not in pictured]
        if left:
            beside[other] = left
    return beside


def _beside_row(
    *, page: Category | Collection, listing: ProductList
) -> QuickLinks | None:
    """Return the pages beside one that nothing divides, or None without any.

    In a theme and in Gifts they are the other pages there, after the one for all of
    them. In any other group the nearest ones in the order of the shop come first.
    """
    theme = page.parent if isinstance(page, Category) else page.theme
    if theme is not None and theme.is_active:
        beside = list_theme_pages(theme=theme)
        name = _get_whole_name(theme=theme, pages=beside, is_own=False)
        label = get_more_label(page=theme)
        return _row_beside(
            label=label,
            page=page,
            listing=listing,
            pages=beside,
            over=(theme, name),
            is_short=False,
        )
    group = page.group if isinstance(page, Collection) else None
    if group is None or isinstance(page, Category):
        return None
    sections = read_group_sections(group=group)
    listed = group.listed_collection
    if listed is not None:
        beside = [row for rows in sections.values() for row in rows]
        beside = [row for row in beside if get_final_page(page=row) is row]
        label = get_more_label(page=group)
        return _row_beside(
            label=label,
            page=page,
            listing=listing,
            pages=beside,
            over=(group, listed.name),
            is_short=True,
        )
    beside = sections.get(page.section, [])
    if page in beside:
        place = beside.index(page)
        near = sorted(range(len(beside)), key=lambda n: abs(n - place))
        beside = [beside[n] for n in near]
    return _row_beside(
        label=_get_beside_label(collection=page, group=group),
        page=page,
        listing=listing,
        pages=beside,
        over=None,
        is_short=True,
    )


def _row_beside(
    *,
    label: str,
    page: Category | Collection,
    listing: ProductList,
    pages: Iterable[Category | Collection],
    over: tuple[Page, str] | None,
    is_short: bool,
) -> QuickLinks | None:
    """Return a row with a page, the ones beside it and the one over them.

    None when it would hold nothing but the page itself.

    Args:
        over: The page that all of them belong to, and what its picture says.
        is_short: Whether pages go by their short names.
    """
    whole = None
    if over is not None:
        target, name = over
        filters = _carry_filters(listing=listing, page=page, target=target, own={})
        [total] = _count_pages(pages=[(target, filters or {})])
        whole = QuickLink(
            slug="all",
            name=name,
            total=total,
            is_current=False,
            url=add_filters(url=get_page_url(page=target), filters=filters or {}),
        )
    others = [row for row in pages if get_final_page(page=row) != page]
    row = _pages_row(
        label=label,
        pages=[page, *others],
        page=page,
        listing=listing,
        whole=whole if whole is not None and whole.total else None,
        is_short=is_short,
    )
    return row if others else None


def _carry_filters(
    *, listing: ProductList, page: Page | None, target: Page, own: Selected
) -> Selected | None:
    """Return the filters of a list as they go along to another page.

    None when nothing can fit them. A category stays behind when another one opens, and
    on a theme, whose pictures ask the same.

    Args:
        target: The page that opens.
        own: What the link to it sets by itself. Of two prices the part in both holds.
    """
    filters = dict(listing.selected)
    is_theme = isinstance(page, Category) and page.parent_id is None
    if is_theme or isinstance(target, Category):
        filters.pop(CATEGORY_KEY, None)
    prices = [*own.get(PRICE_KEY, []), *filters.get(PRICE_KEY, [])]
    if prices:
        price = get_overlap(options=prices)
        if not price:
            return None
        filters[PRICE_KEY] = [price]
    return filters


def _count_pages(*, pages: Sequence[tuple[Page, Selected]]) -> list[int]:
    """Return the number of pieces in stock on pages with filters set, in one query."""
    if not pages:
        return []
    held = [
        page.listed_collection if isinstance(page, CollectionGroup) else page
        for page, _ in pages
    ]
    collections = [page for page in held if isinstance(page, Collection)]
    prefetch_related_objects(collections, "lines")
    lines = [line for collection in collections for line in collection.lines.all()]
    prefetch_related_objects(lines, "categories", "values")
    children = read_category_children()
    choices = {
        (key, *options): get_choice_condition(key=key, options=options)
        for _, filters in pages
        for key, options in filters.items()
    }
    pinned = defaultdict(list)
    for collection_id, product_id in CollectionProduct.objects.filter(
        collection__in=collections
    ).values_list("collection_id", "product_id"):
        pinned[collection_id].append(product_id)
    counts = {}
    for n, (page, filters) in enumerate(pages):
        condition = _get_condition(page=page, children=children, pinned=pinned)
        for key, options in filters.items():
            condition &= choices[key, *options]
        counts[f"page_{n}"] = Count("pk", filter=condition)
    products = annotate_sold_out(products=list_products()).filter(is_sold_out=False)
    if any(line.is_parcel for line in lines):
        parcels = list_parcel_variants().filter(product=OuterRef("pk"))
        products = products.annotate(goes_in_parcel=Exists(parcels))
    totals = products.order_by().aggregate(**counts)
    return [totals[name] for name in counts]


def _get_condition(
    *,
    page: Page,
    children: Mapping[int | None, Sequence[int]],
    pinned: Mapping[int, Sequence[int]],
) -> Q:
    """Return the condition on list_products that the pieces of a page meet.

    Args:
        children: What read_category_children returned.
        pinned: The ids of the pinned products of each collection, by its id.
    """
    if isinstance(page, CollectionGroup):
        listed = page.listed_collection
        if listed is None:
            return Q(pk__in=[])
        page = listed
    if isinstance(page, Collection):
        belonging = get_collection_condition(
            collection=page,
            children=children,
            pinned_ids=pinned.get(page.pk, ()),
            parcel=Q(goes_in_parcel=True),
        )
        return belonging & Q(is_out_of_collections=False)
    ids = get_category_branch_ids(category_ids=[page.pk], children=children)
    return Q(category_id__in=ids)


def _count_values(
    *, key: str, listing: ProductList, selected: Selected
) -> Counter[str]:
    """Count the pieces in stock of a page by their values of a filter.

    Args:
        selected: The filters that count, of which that of key itself is left out.
    """
    others = {name: options for name, options in selected.items() if name != key}
    counts: Counter[str] = Counter()
    for piece in _list_fitting(listing=listing, selected=others):
        counts.update(piece.options[key])
    return counts


def _count_fitting(*, listing: ProductList, selected: Selected) -> int:
    """Return the number of pieces in stock of a page that fit filters."""
    return sum(1 for _ in _list_fitting(listing=listing, selected=selected))


def _list_fitting(*, listing: ProductList, selected: Selected) -> Iterable[Piece]:
    """Return the pieces in stock of a page that fit filters."""
    chosen = [(key, set(options)) for key, options in selected.items()]
    return (
        piece
        for piece in listing.pieces
        if not piece.is_sold_out
        and all(options & piece.options[key] for key, options in chosen)
    )


def _link_keys(*, page: Page | None) -> list[str]:
    """Return the filters that the pictures of a page can set, first choice first."""
    if isinstance(page, Category | Collection) and page.link_attribute is not None:
        return [page.link_attribute.slug]
    if isinstance(page, Category):
        return [KIND_KEY, SUBJECT_KEY, STYLE_KEY]
    if isinstance(page, Collection) and is_subject_page(page=page):
        return [KIND_KEY]
    return [CATEGORY_KEY]


def _list_parts(*, key: str, listing: ProductList) -> list[tuple[str, str]]:
    """Return the values of a filter that divide a page, as filter key and value.

    Each has PICTURE_MIN_PIECES pieces in stock and at most PICTURE_MAX_SHARE of them
    all: fewer say nothing, and more divide nothing. The largest comes first, and the
    likes of "Other birds" last. Where the subcategories of several themes stand side by
    side, the largest of each theme leads if it holds LEADING_MIN_SHARE of the page:
    a living room holds more than animals. None divide it when together they leave out
    most of the pieces.

    In place of a subcategory of PARTLY_FILED stands the subject it gives, as its
    picture on a room or a material means all of them.
    """
    in_stock = [piece for piece in listing.pieces if not piece.is_sold_out]
    held = Counter(
        (name, value)
        for piece in in_stock
        for name in {key, SUBJECT_KEY}
        for value in piece.options.get(name, ())
    )
    labels = listing.labels.get(key, {})
    parts = [
        (SUBJECT_KEY, PARTLY_FILED[value])
        if key == CATEGORY_KEY and value in PARTLY_FILED
        else (key, value)
        for value in labels
        if held[key, value]
    ]
    total = len(in_stock)
    useful = [
        part
        for part in parts
        if PICTURE_MIN_PIECES <= held[part] <= PICTURE_MAX_SHARE * total
    ]
    shown = sum(
        any(value in piece.options[name] for name, value in useful)
        for piece in in_stock
    )
    if shown < ROW_MIN_SHARE * total:
        return []
    useful.sort(
        key=lambda part: (is_rest(label=listing.labels[part[0]][part[1]]), -held[part])
    )
    if key != CATEGORY_KEY:
        return useful
    themes = {
        PARTLY_FILED.get(value, value): theme
        for value, theme in listing.headings[key].items()
    }
    leading: dict[str, tuple[str, str]] = {}
    for part in useful:
        if held[part] >= LEADING_MIN_SHARE * total:
            leading.setdefault(themes.get(part[1], part[1]), part)
    first = list(leading.values())
    return [*first, *(part for part in useful if part not in first)]


def _part_photos(
    *, parts: Iterable[tuple[str, str]], listing: ProductList
) -> dict[tuple[str, str], Photo]:
    """Return a photo of a piece in stock for each value of a filter, no piece twice.

    The piece with the fewest values of the filter goes first, so that Horses shows a
    horse and not a horse with a rider and a dog. One that is left out of collections
    stands for no group.
    """
    chosen: dict[tuple[str, str], int] = {}
    for part in parts:
        key, value = part
        fitting = [
            piece
            for piece in listing.pieces
            if value in piece.options[key]
            and not (piece.is_sold_out or piece.is_out_of_collections)
        ]
        fitting.sort(key=lambda piece: len(piece.options[key]))
        fresh = [piece.pk for piece in fitting if piece.pk not in chosen.values()]
        if fresh or fitting:
            chosen[part] = (fresh or [fitting[0].pk])[0]
    images = get_product_photos(product_ids=chosen.values())
    return {
        part: Photo(picture=images[pk].picture, is_styled=images[pk].is_styled)
        for part, pk in chosen.items()
        if pk in images
    }


def _theme_neighbours(*, page: Category, menu: Menu | None) -> list[LinkSection]:
    """Return the other subcategories of the theme, and what the category lists.

    A theme has its own subcategories over its pieces, so nothing follows them.
    """
    if page.parent is None or not page.parent.is_active:
        return []
    own = get_page_url(page=page)
    beside = _read_theme_links(theme=page.parent, menu=menu)
    links = [link for link in beside if link.url != own]
    links += [
        get_page_link(page=collection)
        for collection in list_open_collections().filter(listed_in=page)
    ]
    return _section(
        name=get_more_label(page=page.parent), links=links, all_of=page.parent
    )


def _read_theme_links(*, theme: Category, menu: Menu | None) -> list[PageLink]:
    """Return list_theme_links, from the menu when that lists the theme."""
    for row in menu.themes if menu else ():
        if row.slug == theme.slug:
            return row.subcategories
    return list_theme_links(theme=theme)


def _collection_neighbours(
    *, collection: Collection, menu: Menu | None
) -> list[LinkSection]:
    """Return the pages beside a collection: its theme's, its parent's or its group's.

    Of a group these are the ones of its section, those with the most pieces first.
    """
    own = get_page_url(page=collection)
    theme, wider = _online_over(collection=collection)
    if theme is not None:
        beside = _read_theme_links(theme=theme, menu=menu)
        links = [link for link in beside if link.url != own]
        return _section(name=get_more_label(page=theme), links=links, all_of=theme)
    if wider is not None:
        siblings = list_open_collections().filter(parent=wider)
        links = [get_page_link(page=wider)]
        links += [get_page_link(page=row) for row in siblings if row != collection]
        return _section(name=get_more_label(page=wider), links=links)
    narrower = [
        get_page_link(page=row)
        for row in list_open_collections().filter(parent=collection)
    ]
    group = collection.group
    if group is None:
        return _section(name=get_more_label(page=collection), links=narrower)
    beside = (
        list_open_collections()
        .filter(group=group, section=collection.section)
        .exclude(pk=collection.pk)
        .order_by("-stock_count", "sortable_order")[:NEIGHBOURS]
    )
    links = narrower + [get_page_link(page=row, name=row.short_name) for row in beside]
    name = _get_beside_label(collection=collection, group=group)
    return _section(name=name, links=links, all_of=group)


def _get_beside_label(*, collection: Collection, group: CollectionGroup) -> str:
    """Return the heading over the others of a group, or of a section of it."""
    if collection.section:
        return f"More {collection.section.lower()}"
    return get_more_label(page=group)


def _keep_filters(
    *, sections: list[LinkSection], listing: ProductList
) -> list[LinkSection]:
    """Return sections with the filters of a list set in every link."""
    kept = {
        key: values for key, values in listing.selected.items() if key not in PAGE_KEYS
    }

    def keep(link: PageLink) -> PageLink:
        return replace(link, url=add_filters(url=link.url, filters=kept))

    return [
        replace(
            section,
            links=[keep(link) for link in section.links],
            whole=keep(section.whole) if section.whole else None,
        )
        for section in sections
    ]


def _section(
    *, name: str, links: list[PageLink], all_of: Page | None = None
) -> list[LinkSection]:
    """Return a section of links with one to the whole of a page, or none at all."""
    if not links:
        return []
    whole = None
    if all_of is not None:
        whole = PageLink(
            name=get_all_label(page=all_of),
            url=get_page_url(page=all_of),
            line="",
            photo=None,
        )
    return [LinkSection(name=name, links=links, whole=whole)]


def _other_forms(*, page: Category, listing: ProductList) -> list[LinkSection]:
    """Return the kinds of piece in other themes that show what this page shows.

    Animals leads to fountains, vases, money boxes and bookends with animals.
    """
    name, values = _main_subject(listing=listing)
    if not values or page.parent is None:
        return []
    shown = {value.pk: value.slug for value in values}
    showing = ProductAttributeValue.objects.filter(value__in=shown).values("product")
    held = ProductAttributeValue.objects.filter(
        product=OuterRef("pk"), value__attribute__slug__in=[KIND_KEY, SUBJECT_KEY]
    )
    rows = (
        annotate_sold_out(products=list_products())
        .filter(is_sold_out=False, pk__in=showing)
        .exclude(category_id__in=get_category_branch_ids(category_ids=[page.parent.pk]))
        .values_list("category_id", ArraySubquery(held.values("value_id")))
    )
    kinds = AttributeValue.objects.filter(attribute__slug=KIND_KEY).in_bulk()
    places: dict[int, set[int]] = defaultdict(set)
    subjects: dict[int, set[int]] = defaultdict(set)
    counts: Counter[int] = Counter()
    for category_id, value_ids in rows:
        for kind in kinds.keys() & set(value_ids):
            counts[kind] += 1
            places[kind].add(category_id)
            subjects[kind].update(shown.keys() & set(value_ids))
    homes = Category.objects.filter(is_active=True).select_related("parent").in_bulk()
    links = []
    ranked = sorted(kinds, key=lambda pk: (-counts[pk], kinds[pk].sortable_order))
    for kind in ranked:
        home = _common_page(
            categories=[homes[pk] for pk in places[kind] if pk in homes]
        )
        if home is None or counts[kind] < OPTION_MIN_PRODUCTS:
            continue
        filters = {SUBJECT_KEY: [shown[pk] for pk in shown if pk in subjects[kind]]}
        if kinds[kind].name != home.name:
            filters = {KIND_KEY: [kinds[kind].slug], **filters}
        url = add_filters(url=get_page_url(page=home), filters=filters)
        links.append(PageLink(name=kinds[kind].name, url=url, line="", photo=None))
    return _section(name=f"{name} in other forms", links=links[:OTHER_FORMS])


def _common_page(*, categories: Sequence[Category]) -> Category | None:
    """Return the one category, or the theme that all of categories belong to.

    None without one, or while that theme is offline.
    """
    if len(categories) == 1:
        return categories[0]
    themes = {category.parent for category in categories}
    theme = themes.pop() if len(themes) == 1 else None
    return theme if theme is not None and theme.is_active else None


def _main_subject(*, listing: ProductList) -> tuple[str, list[AttributeValue]]:
    """Return what MAIN_SUBJECT_SHARE of a list shows, by its name and its values.

    That is one subject, or else a group of them, such as Animals. ("", []) without
    either.
    """
    values = {
        value.slug: value
        for value in AttributeValue.objects.filter(attribute__slug=SUBJECT_KEY)
    }
    single: Counter[str] = Counter()
    grouped: Counter[str] = Counter()
    for piece in listing.pieces:
        subjects = [values[slug] for slug in piece.options.get(SUBJECT_KEY, ())]
        single.update(value.slug for value in subjects)
        grouped.update({value.group for value in subjects if value.group})
    enough = MAIN_SUBJECT_SHARE * len(listing.pieces)
    for slug, count in single.most_common(1):
        if count >= enough:
            return values[slug].name, [values[slug]]
    for group, count in grouped.most_common(1):
        if count >= enough:
            return group, [row for row in values.values() if row.group == group]
    return "", []
