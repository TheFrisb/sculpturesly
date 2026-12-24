from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from django.contrib.postgres.expressions import ArraySubquery
from django.db.models import OuterRef

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    CollectionGroup,
    ProductAttributeValue,
)
from catalog.selectors import (
    get_active_category_path,
    get_category_branch_ids,
    get_value_collections,
    list_products,
)
from discovery.selectors.filters import (
    CATEGORY_KEY,
    KIND_KEY,
    OPTION_MAX_SHARE,
    OPTION_MIN_PRODUCTS,
    STYLE_KEY,
    ProductList,
    get_first_count,
    get_more_values_label,
)
from discovery.selectors.pages import (
    SUBJECT_KEY,
    LinkSection,
    Page,
    PageLink,
    Photo,
    add_filters,
    get_all_label,
    get_more_label,
    get_page_link,
    get_page_url,
    get_product_photos,
    is_subject_page,
    list_collection_products,
    list_open_collections,
    list_theme_links,
)
from suppliers.selectors import annotate_sold_out

FIRST_LINKS = 7
MIN_LINKS = 2
OTHER_FORMS = 4
NEIGHBOURS = 8
MAIN_SUBJECT_SHARE = 0.9
PAGE_KEYS = frozenset({CATEGORY_KEY, KIND_KEY, SUBJECT_KEY})


@dataclass(frozen=True, slots=True)
class QuickLink:
    """A picture link over the pieces of a page.

    It opens url, or without one sets selected as filters on the page.
    """

    name: str
    photo: Photo | None
    url: str = ""
    selected: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QuickLinks:
    """The picture links of a page: the first ones, and those that a visitor opens.

    more_label names the others, such as "8 more subjects", and is empty without any.
    """

    first: list[QuickLink]
    others: list[QuickLink]
    more_label: str


def get_quick_links(*, page: Page | None, listing: ProductList) -> QuickLinks:
    """Return the picture links that divide the pieces of a page.

    Those of a theme open its subcategories, all of them. On every other page a link
    sets one value of a filter: the page's own link_attribute, or the kind of piece on
    a subcategory and on the page of a subject, and the subcategory where themes are
    mixed. A subcategory with a single kind takes the subject, then the style.

    A value needs OPTION_MIN_PRODUCTS pieces in stock and at most OPTION_MAX_SHARE of
    the list, where a piece that is left out of collections does not count: it stands
    for no group. There are no links with fewer than MIN_LINKS such values, once a
    filter is set, or on an index page.

    Args:
        page: None for all pieces and for the results of a search.
        listing: What get_product_list returned for the page.
    """
    nothing = QuickLinks(first=[], others=[], more_label="")
    if listing.selected or isinstance(page, CollectionGroup):
        return nothing
    if isinstance(page, Category) and page.parent_id is None:
        links = [
            QuickLink(name=link.name, photo=link.photo, url=link.url)
            for link in list_theme_links(theme=page)
        ]
        return QuickLinks(first=links, others=[], more_label="")
    for key in _link_keys(page=page):
        values = _usable_values(key=key, listing=listing)
        if len(values) >= MIN_LINKS:
            photos = _value_photos(key=key, values=values, listing=listing)
            links = [
                QuickLink(
                    name=listing.labels[key][value],
                    photo=photos.get(value),
                    selected={key: [value]},
                )
                for value in values
            ]
            shown = get_first_count(total=len(links), first=FIRST_LINKS)
            others = links[shown:]
            return QuickLinks(
                first=links[:shown],
                others=others,
                more_label=get_more_values_label(key=key, count=len(others)),
            )
    return nothing


def get_whole_subject(*, page: Page | None, listing: ProductList) -> PageLink | None:
    """Return the link to the page of a subject that is chosen on a category.

    Its name counts the pieces there, "All 36 lions & big cats in the shop". None
    unless exactly one subject is chosen and its page holds more pieces than this one.
    """
    chosen = listing.selected.get(SUBJECT_KEY, [])
    if not isinstance(page, Category) or len(chosen) != 1:
        return None
    value = AttributeValue.objects.get(attribute__slug=SUBJECT_KEY, slug=chosen[0])
    subject = get_value_collections(values=[value]).get(value.pk)
    if subject is None or subject.opens_category_id is not None:
        return None
    count = list_collection_products(collection=subject).count()
    here = sum(chosen[0] in piece.options[SUBJECT_KEY] for piece in listing.pieces)
    if count <= here:
        return None
    label = get_all_label(page=subject)
    counted = label.replace("All ", f"All {count} ", 1)
    if counted == label:
        counted = f"{label} ({count})"
    return PageLink(
        name=f"{counted} in the shop",
        url=get_page_url(page=subject),
        line="",
        photo=None,
    )


def get_next_pages(*, page: Page | None, listing: ProductList) -> list[LinkSection]:
    """Return the links that follow the pieces of a page: where to look next.

    On a subcategory they are the kinds of piece in other themes that show the same
    subject, unless a filter is set, and the other subcategories of the theme. On a
    collection they are its neighbours. The links within a theme set the filters of the
    page again, without those of PAGE_KEYS, which say what a page shows.
    """
    if isinstance(page, Category):
        sections = [] if listing.selected else _other_forms(page=page, listing=listing)
        beside = _theme_neighbours(page=page)
        return [*sections, *_keep_filters(sections=beside, listing=listing)]
    if isinstance(page, Collection):
        beside = _collection_neighbours(collection=page)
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


def _link_keys(*, page: Page | None) -> list[str]:
    """Return the filters that the links of a page can set, the first choice first."""
    if isinstance(page, Category | Collection) and page.link_attribute is not None:
        return [page.link_attribute.slug]
    if isinstance(page, Category):
        return [KIND_KEY, SUBJECT_KEY, STYLE_KEY]
    if isinstance(page, Collection) and is_subject_page(page=page):
        return [KIND_KEY]
    return [CATEGORY_KEY]


def _usable_values(*, key: str, listing: ProductList) -> list[str]:
    """Return the values of a filter that divide the list, most pieces first."""
    held: Counter[str] = Counter()
    in_stock: Counter[str] = Counter()
    pieces = [piece for piece in listing.pieces if not piece.is_out_of_collections]
    for piece in pieces:
        held.update(piece.options.get(key, ()))
        if piece.is_in_stock:
            in_stock.update(piece.options.get(key, ()))
    most = OPTION_MAX_SHARE * len(pieces)
    return [
        value
        for value, count in in_stock.most_common()
        if value in listing.labels[key]
        and count >= OPTION_MIN_PRODUCTS
        and held[value] <= most
    ]


def _value_photos(
    *, key: str, values: Sequence[str], listing: ProductList
) -> dict[str, Photo]:
    """Return a photo of a piece in stock for each value, no piece twice.

    The piece with the fewest values of the filter goes first, so that Horses shows a
    horse and not a horse with a rider and a dog.
    """
    chosen: dict[str, int] = {}
    for value in values:
        fitting = [
            piece
            for piece in listing.pieces
            if piece.is_in_stock
            and not piece.is_out_of_collections
            and value in piece.options[key]
        ]
        fitting.sort(key=lambda piece: len(piece.options[key]))
        fresh = (piece.pk for piece in fitting if piece.pk not in chosen.values())
        chosen[value] = next(fresh, fitting[0].pk)
    images = get_product_photos(product_ids=chosen.values())
    return {
        value: Photo(picture=images[pk].picture, is_styled=images[pk].is_styled)
        for value, pk in chosen.items()
        if pk in images
    }


def _theme_neighbours(*, page: Category) -> list[LinkSection]:
    """Return the other subcategories of the theme, and what the category lists.

    A theme has its own subcategories over its pieces, so nothing follows them.
    """
    if page.parent is None or not page.parent.is_active:
        return []
    own = get_page_url(page=page)
    links = [link for link in list_theme_links(theme=page.parent) if link.url != own]
    links += [
        get_page_link(page=collection)
        for collection in list_open_collections().filter(listed_in=page)
    ]
    return _section(
        name=get_more_label(page=page.parent), links=links, all_of=page.parent
    )


def _collection_neighbours(*, collection: Collection) -> list[LinkSection]:
    """Return the pages beside a collection: its theme's, its parent's or its group's.

    Of a group these are the ones of its section, those with the most pieces first.
    """
    own = get_page_url(page=collection)
    theme, wider = _online_over(collection=collection)
    if theme is not None:
        links = [link for link in list_theme_links(theme=theme) if link.url != own]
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
    name = get_more_label(page=group)
    if collection.section:
        name = f"More {collection.section.lower()}"
    return _section(name=name, links=links, all_of=group)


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
