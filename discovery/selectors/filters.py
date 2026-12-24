from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from functools import reduce
from operator import or_

from django.conf import settings
from django.contrib.postgres.expressions import ArraySubquery
from django.db.models import OuterRef, Q, QuerySet

from catalog.models import (
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
)
from catalog.selectors import (
    KIND_SLUG,
    get_category_branch_ids,
    get_value_collections,
)
from discovery.selectors.pages import (
    Page,
    Photo,
    get_page_photo,
    is_subject_page,
    list_page_products,
)
from suppliers.selectors import annotate_sold_out

CATEGORY_KEY = "category"
KIND_KEY = KIND_SLUG
PRICE_KEY = "price"
SIZE_KEY = "size"
STYLE_KEY = "style"
STOCK_KEY = "stock"
IN_STOCK = "in"
RESERVED_KEYS = frozenset(
    {CATEGORY_KEY, PRICE_KEY, SIZE_KEY, STOCK_KEY, "sort", "page", "q", "all"}
)
PRICE_CAPS = (50, 100, 200, 500)
PRICE_STEPS = ((500, 1000), (1000, None))
SIZE_STEPS = ((0, 20), (20, 30), (30, 50), (50, 80), (80, 150), (150, None))
FACET_MIN_PRODUCTS = 15
FACET_MIN_COVERAGE = 0.3
FACET_MIN_OPTIONS = 2
OPTION_MIN_PRODUCTS = 3
OPTION_MAX_SHARE = 0.9
FIRST_OPTIONS = 10
FEW_PRODUCTS = 8
WIDER_LISTS = 3
CURRENCY_SIGN = {"EUR": "€"}.get(settings.STORE_CURRENCY, f"{settings.STORE_CURRENCY} ")
VALUE_NOUNS = {CATEGORY_KEY: "categories", KIND_KEY: "kinds of piece"}


@dataclass(frozen=True, slots=True)
class FacetOption:
    """A choice of a filter with the number of products it would show.

    options are the subcategories under a theme; is_partial is True while some of them
    are selected and others are not. group is the heading that a value belongs under,
    such as Animals.
    """

    value: str
    label: str
    count: int
    is_selected: bool
    is_partial: bool = False
    group: str = ""
    photo: Photo | None = None
    options: list["FacetOption"] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Facet:
    """A filter of a product list. One with is_single takes one choice."""

    key: str
    label: str
    options: list[FacetOption]
    is_single: bool = False

    @property
    def first_options(self) -> list[FacetOption]:
        """Return the options that show at once."""
        return self.options[: self._first_count]

    @property
    def other_options(self) -> list[FacetOption]:
        """Return the options that a visitor opens."""
        return self.options[self._first_count :]

    @property
    def more_label(self) -> str:
        """Return the label that opens other_options, such as "6 more subjects"."""
        return get_more_values_label(key=self.key, count=len(self.other_options))

    @property
    def is_other_selected(self) -> bool:
        """Return whether one of other_options is selected."""
        return any(option.is_selected for option in self.other_options)

    @property
    def _first_count(self) -> int:
        return get_first_count(total=len(self.options), first=FIRST_OPTIONS)

    @property
    def selected_options(self) -> list[FacetOption]:
        """Return the choices in effect; a whole theme stands for its subcategories."""
        selected = []
        for option in self.options:
            if option.is_selected:
                selected.extend([option] if option.value else [])
            else:
                selected.extend(row for row in option.options if row.is_selected)
        return selected


@dataclass(frozen=True, slots=True)
class WiderList:
    """The list that is left when one filter is taken off.

    labels name the choices that stay, such as "Bronze" and "In stock".
    """

    labels: list[str]
    selected: dict[str, list[str]]
    total: int


@dataclass(frozen=True, slots=True)
class Piece:
    """What the filters read of a product: the options it has, by filter key."""

    pk: int
    options: dict[str, set[str]]
    is_out_of_collections: bool

    @property
    def is_in_stock(self) -> bool:
        """Return whether a variant can be sold."""
        return bool(self.options[STOCK_KEY])


@dataclass(frozen=True, slots=True)
class ProductList:
    """The products of a page after its filters, and what can still be chosen.

    pieces are the products before any filter, in the order of the page, and labels
    names every option they can have but the themes, also of filters that are not
    offered. stock is the switch In stock only, or None on a page where it changes
    nothing. selected holds the choices in effect by filter key; removed names the ones
    no product of the page has, which were taken off. wider is filled while fewer than
    FEW_PRODUCTS are left. A list that was not counted has only the first four fields.
    """

    products: QuerySet[Product]
    total: int
    selected: dict[str, list[str]]
    labels: dict[str, dict[str, str]]
    facets: list[Facet] = field(default_factory=list)
    stock: Facet | None = None
    removed: list[str] = field(default_factory=list)
    wider: list[WiderList] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)

    @property
    def selected_facets(self) -> list[Facet]:
        """Return the filters with a choice, the switch In stock only last."""
        facets = [*self.facets, *([self.stock] if self.stock else [])]
        return [facet for facet in facets if facet.selected_options]


@dataclass(frozen=True, slots=True)
class _Filter:
    """A filter before counting: the label of each option in order.

    parents names the theme of a subcategory, and values the attribute value of an
    option.
    """

    key: str
    label: str
    labels: dict[str, str]
    parents: dict[str, str] = field(default_factory=dict)
    values: dict[str, AttributeValue] = field(default_factory=dict)
    is_single: bool = False
    is_ordered: bool = False

    @property
    def leaves(self) -> dict[str, str]:
        """Return the options that hold no others, without the themes."""
        themes = set(self.parents.values())
        return {
            value: label for value, label in self.labels.items() if value not in themes
        }


def get_product_list(
    *,
    products: QuerySet[Product],
    selected: Mapping[str, Sequence[str]],
    categories: Sequence[Category] = (),
    is_counted: bool = True,
) -> ProductList:
    """Filter the products of a page and count what every other choice would show.

    Options of one filter are alternatives, and all filters must fit. A count applies
    the choices of the other filters but not those of its own.

    A filter is offered when it divides the page: there are FACET_MIN_PRODUCTS products,
    FACET_MIN_COVERAGE of them have a value for it, and FACET_MIN_OPTIONS of its options
    hold OPTION_MIN_PRODUCTS each; one such option is enough for the price, which has
    "Any price" beside it. An option that holds OPTION_MAX_SHARE of the products is left
    out, as choosing it changes nothing. All of this is judged before any choice, so the
    filters stay the same while a visitor chooses. What is selected always stays, so it
    can be taken off.

    Args:
        products: Unfiltered queryset from list_products.
        selected: Chosen options by filter key: "price", "size", "stock", "category" or
            the slug of an attribute. Unknown keys and options are ignored.
        categories: The first level of the filter Category, for a page that mixes
            them. Without it the page offers the kind of piece instead.
        is_counted: Whether to count what the filters offer. The next cards of a list
            do without, which takes a fraction of the time. A choice that no product
            has is then not taken off, and leaves nothing.

    Returns:
        The list. Its filters are the price, the size, the category and the attributes
        in their order, the kind of piece after the first three.
    """
    filters = _read_filters(categories=categories)
    labels = {row.key: row.leaves for row in filters}
    known = _read_known(filters=filters, selected=selected)
    if not is_counted:
        left = filter_products(products=products, selected=known)
        return ProductList(
            products=left, total=left.count(), selected=known, labels=labels
        )
    pieces = _read_pieces(products=products, filters=filters, categories=categories)
    held = _count(pieces=pieces)
    chosen, removed = _read_choices(filters=filters, held=held, known=known)
    filters = _offered(filters=filters, pieces=pieces, held=held, chosen=chosen)
    counts: Counter[tuple[str, str]] = Counter()
    matching = []
    freed: Counter[str] = Counter()
    for piece in pieces:
        failed = [
            key for key, options in chosen.items() if not options & piece.options[key]
        ]
        if not failed:
            matching.append(piece.pk)
        if len(failed) > 1:
            continue
        for key, options in piece.options.items():
            if not failed or failed == [key]:
                counts.update((key, option) for option in options)
        freed.update(failed)
    totals = {key: len(matching) + freed[key] for key in chosen}
    photos = _read_photos(filters=filters)
    facets = [
        _facet(
            row=row,
            held=held,
            counts=counts,
            chosen=chosen.get(row.key, set()),
            total=totals.get(row.key, len(matching)),
            photos=photos,
        )
        for row in filters
    ]
    listed = [facet for facet in facets if facet.key != STOCK_KEY]
    stock = next((facet for facet in facets if facet.key == STOCK_KEY), None)
    result = ProductList(
        products=products.filter(pk__in=matching) if chosen else products,
        total=len(matching),
        facets=listed,
        stock=stock,
        selected={
            facet.key: [option.value for option in facet.selected_options]
            for facet in facets
            if facet.selected_options
        },
        removed=removed,
        pieces=pieces,
        labels=labels,
    )
    if chosen and result.total < FEW_PRODUCTS:
        return replace(result, wider=_wider(result=result, totals=totals))
    return result


def get_page_list(
    *,
    page: Page | None,
    selected: Mapping[str, Sequence[str]],
    is_counted: bool = True,
) -> ProductList:
    """Return get_product_list for a page of pieces, or for all pieces without one.

    A theme is filtered by its subcategories and a subcategory by the kind of piece.
    So is the page of a subject; every other page mixes the themes and is filtered by
    these.
    """
    return get_product_list(
        products=list_page_products(page=page),
        selected=selected,
        categories=get_first_categories(page=page),
        is_counted=is_counted,
    )


def filter_products(
    *, products: QuerySet[Product], selected: Mapping[str, Sequence[str]]
) -> QuerySet[Product]:
    """Limit products to those that get_product_list keeps for the same choices.

    It counts nothing, which makes it the quick way to ask whether choices leave a
    piece. A choice that no product has leaves nothing.

    Args:
        products: Queryset from list_products.
        selected: Chosen options by filter key.
    """
    conditions = []
    for key, options in selected.items():
        if key == PRICE_KEY:
            conditions.append(
                _in_ranges(field="min_price", options=options, low="gt", high="lte")
            )
        elif key == SIZE_KEY:
            conditions.append(
                _in_ranges(
                    field="size_mm", options=options, low="gte", high="lt", scale=10
                )
            )
        elif key == STOCK_KEY:
            products = annotate_sold_out(products=products)
            conditions.append(Q(is_sold_out=False))
        elif key == CATEGORY_KEY:
            chosen = Category.objects.filter(slug__in=options, is_active=True)
            ids = get_category_branch_ids(
                category_ids=chosen.values_list("pk", flat=True)
            )
            conditions.append(Q(category_id__in=ids))
        else:
            holding = ProductAttributeValue.objects.filter(
                value__attribute__slug=key, value__slug__in=options
            )
            conditions.append(Q(pk__in=holding.values("product")))
    return products.filter(*conditions)


def get_first_categories(*, page: Page | None = None) -> list[Category]:
    """Return the first level of the filter Category on a page, empty without it.

    Without a page it is that of all pieces and of search results.
    """
    if isinstance(page, Category):
        return list(page.children.filter(is_active=True))
    if page is not None and is_subject_page(page=page):
        return []
    return list(Category.objects.filter(parent=None, is_active=True))


def get_first_count(*, total: int, first: int) -> int:
    """Return how many of total rows show at once: first, or all with one row more."""
    return total if total == first + 1 else first


def get_more_values_label(*, key: str, count: int) -> str:
    """Return the label that opens count more values of a filter, or an empty one."""
    return f"{count} more {VALUE_NOUNS.get(key, f'{key}s')}" if count else ""


def get_price_label(*, low: int, high: int | None) -> str:
    """Return the words for the prices over low and up to high."""
    if high is None:
        return f"Over {CURRENCY_SIGN}{low:,}"
    if not low:
        return f"Up to {CURRENCY_SIGN}{high:,}"
    return f"{CURRENCY_SIGN}{low:,} to {CURRENCY_SIGN}{high:,}"


def get_size_label(*, low: int, high: int | None) -> str:
    """Return the words for the sizes from low to under high, in cm."""
    if high is None:
        return f"Over {low} cm"
    return f"{low} to {high} cm" if low else f"Under {high} cm"


def _read_filters(*, categories: Sequence[Category]) -> list[_Filter]:
    """Return every filter with all its options, before a product is counted."""
    attributes: dict[int, _Filter] = {}
    for value in (
        AttributeValue.objects.filter(attribute__is_filterable=True)
        .exclude(attribute__slug__in=RESERVED_KEYS)
        .select_related("attribute")
        .order_by(
            "attribute__sortable_order", "attribute__name", "sortable_order", "name"
        )
    ):
        row = attributes.setdefault(
            value.attribute_id,
            _Filter(key=value.attribute.slug, label=value.attribute.name, labels={}),
        )
        row.labels[value.slug] = value.name
        row.values[value.slug] = value
    others = [row for row in attributes.values() if row.key != KIND_KEY]
    kinds = [row for row in attributes.values() if row.key == KIND_KEY]
    if categories:
        kinds = []
        others.insert(0, _category_filter(categories=categories))
    return [
        _Filter(
            key=PRICE_KEY,
            label="Price",
            labels=_price_labels(),
            is_single=True,
            is_ordered=True,
        ),
        _Filter(key=SIZE_KEY, label="Size", labels=_size_labels(), is_ordered=True),
        *others[:3],
        *kinds,
        *others[3:],
        _Filter(key=STOCK_KEY, label="In stock", labels={IN_STOCK: "In stock"}),
    ]


def _category_filter(*, categories: Sequence[Category]) -> _Filter:
    """Return the filter Category: the given ones, each before its subcategories."""
    children = defaultdict(list)
    for row in Category.objects.filter(is_active=True, parent__in=categories):
        children[row.parent_id].append(row)
    labels = {}
    parents = {}
    for category in categories:
        labels[category.slug] = category.name
        for child in children[category.pk]:
            labels[child.slug] = child.name
            parents[child.slug] = category.slug
    return _Filter(key=CATEGORY_KEY, label="Category", labels=labels, parents=parents)


def _price_labels() -> dict[str, str]:
    """Return the prices to choose from: up to a cap, then between two and over one."""
    steps = [(0, cap) for cap in PRICE_CAPS] + list(PRICE_STEPS)
    return {
        f"{low}-{high or ''}": get_price_label(low=low, high=high)
        for low, high in steps
    }


def _size_labels() -> dict[str, str]:
    """Return the sizes to choose from, by the longest side in cm."""
    return {
        f"{low}-{high or ''}": get_size_label(low=low, high=high)
        for low, high in SIZE_STEPS
    }


def _read_pieces(
    *,
    products: QuerySet[Product],
    filters: Sequence[_Filter],
    categories: Sequence[Category],
) -> list[Piece]:
    """Return the products of a page, in its order, with the options each has."""
    places = _category_places(filters=filters) if categories else {}
    options = {
        value.pk: (row.key, slug)
        for row in filters
        for slug, value in row.values.items()
    }
    values = ProductAttributeValue.objects.filter(product=OuterRef("pk"))
    pieces = []
    rows = annotate_sold_out(products=products).values_list(
        "pk",
        "category_id",
        "min_price",
        "size_mm",
        "is_sold_out",
        "is_out_of_collections",
        ArraySubquery(values.values("value_id")),
    )
    for pk, category_id, price, size_mm, is_sold_out, is_left_out, value_ids in rows:
        held: dict[str, set[str]] = {row.key: set() for row in filters}
        for value_id in value_ids:
            if value_id in options:
                key, slug = options[value_id]
                held[key].add(slug)
        held[PRICE_KEY] = _price_options(price=price)
        held[SIZE_KEY] = _size_options(size_mm=size_mm)
        held[STOCK_KEY] = set() if is_sold_out else {IN_STOCK}
        if categories:
            held[CATEGORY_KEY] = places.get(category_id, set())
        pieces.append(Piece(pk=pk, options=held, is_out_of_collections=is_left_out))
    return pieces


def _category_places(*, filters: Sequence[_Filter]) -> dict[int, set[str]]:
    """Return the options of the filter Category by category id.

    A category under one that is no option itself counts for the nearest option above.
    """
    labels = next(row.labels for row in filters if row.key == CATEGORY_KEY)
    categories = {row.pk: row for row in Category.objects.filter(is_active=True)}
    places = {}
    for pk, category in categories.items():
        found: set[str] = set()
        seen = set()
        current: Category | None = category
        while current is not None and current.pk not in seen:
            seen.add(current.pk)
            if current.slug in labels:
                found.add(current.slug)
            current = categories.get(current.parent_id)
        places[pk] = found
    return places


def _price_options(*, price: Decimal | None) -> set[str]:
    """Return the prices to choose from that a price fits; a cap includes itself."""
    if price is None:
        return set()
    options = {f"0-{cap}" for cap in PRICE_CAPS if price <= cap}
    options.update(
        f"{low}-{high or ''}"
        for low, high in PRICE_STEPS
        if price > low and (high is None or price <= high)
    )
    return options


def _size_options(*, size_mm: int | None) -> set[str]:
    """Return the size to choose from that a longest side fits."""
    if size_mm is None:
        return set()
    return {
        f"{low}-{high or ''}"
        for low, high in SIZE_STEPS
        if low * 10 <= size_mm and (high is None or size_mm < high * 10)
    }


def _in_ranges(
    *, field: str, options: Iterable[str], low: str, high: str, scale: int = 1
) -> Q:
    """Return the condition for a field within one of the ranges, such as "30-50".

    Args:
        low: Lookup for the lower end, which a range from 0 leaves out.
        high: Lookup for the upper end, which an open range leaves out.
        scale: What the ends are multiplied by.
    """
    ranges = []
    for option in options:
        start, _, end = option.partition("-")
        condition = Q(**{f"{field}__isnull": False})
        if int(start):
            condition &= Q(**{f"{field}__{low}": int(start) * scale})
        if end:
            condition &= Q(**{f"{field}__{high}": int(end) * scale})
        ranges.append(condition)
    return reduce(or_, ranges, Q(pk__in=[]))


def _count(*, pieces: Iterable[Piece]) -> Counter[tuple[str, str]]:
    """Count the pieces under every option, by filter key and option."""
    return Counter(
        (key, option)
        for piece in pieces
        for key, options in piece.options.items()
        for option in options
    )


def _read_known(
    *, filters: Sequence[_Filter], selected: Mapping[str, Sequence[str]]
) -> dict[str, list[str]]:
    """Return the choices that the filters have, by filter key.

    A filter with one choice takes the last one given.
    """
    known = {}
    for row in filters:
        given = dict.fromkeys(selected.get(row.key, ()))
        options = [value for value in given if value in row.labels]
        if options:
            known[row.key] = options[-1:] if row.is_single else options
    return known


def _read_choices(
    *,
    filters: Sequence[_Filter],
    held: Counter[tuple[str, str]],
    known: Mapping[str, Sequence[str]],
) -> tuple[dict[str, set[str]], list[str]]:
    """Return the choices that a piece of the page has, and the labels of the others.

    A theme stands for all of its subcategories.
    """
    chosen = {}
    removed = []
    for row in filters:
        options = known.get(row.key, ())
        kept = {value for value in options if held[row.key, value]}
        removed.extend(row.labels[value] for value in options if value not in kept)
        if kept:
            chosen[row.key] = kept
    return chosen, removed


def _offered(
    *,
    filters: Sequence[_Filter],
    pieces: Sequence[Piece],
    held: Counter[tuple[str, str]],
    chosen: Mapping[str, set[str]],
) -> list[_Filter]:
    """Return the filters that divide the page, with the options worth choosing."""
    total = len(pieces)
    offered = []
    for row in filters:
        picked = chosen.get(row.key, set())
        if row.key == STOCK_KEY:
            if picked or 0 < held[STOCK_KEY, IN_STOCK] < total:
                offered.append(row)
            continue
        labels = {
            value: label
            for value, label in row.labels.items()
            if held[row.key, value]
            and (value in picked or held[row.key, value] < OPTION_MAX_SHARE * total)
        }
        covered = sum(bool(piece.options[row.key]) for piece in pieces)
        filled = sum(held[row.key, value] >= OPTION_MIN_PRODUCTS for value in labels)
        divides = (
            total >= FACET_MIN_PRODUCTS
            and covered >= FACET_MIN_COVERAGE * total
            and filled >= (1 if row.is_single else FACET_MIN_OPTIONS)
        )
        if divides or picked:
            offered.append(replace(row, labels=labels))
    return offered


def _facet(
    *,
    row: _Filter,
    held: Counter[tuple[str, str]],
    counts: Counter[tuple[str, str]],
    chosen: set[str],
    total: int,
    photos: Mapping[int, Photo],
) -> Facet:
    """Return a filter with its counted options.

    Options without a product are left out unless selected. They come by the number of
    products before any choice, most first, or in their own order for a price or a
    size, so that they keep their places while a visitor chooses. A theme counts as
    selected with all of its subcategories, unless the page has only one of them: that
    one is then named by itself.
    """

    def option(value: str) -> FacetOption:
        below = children.get(value, ())
        nested = [
            option(child)
            for child in below
            if counts[row.key, child] or child in chosen
        ]
        is_selected = value in chosen or (
            len(below) > 1 and all(child in chosen for child in below)
        )
        if is_selected:
            nested = [replace(child, is_selected=True) for child in nested]
        named = row.values.get(value)
        return FacetOption(
            value=value,
            label=row.labels[value],
            count=counts[row.key, value],
            is_selected=is_selected,
            is_partial=not is_selected and any(child in chosen for child in below),
            group=named.group if named else "",
            photo=photos.get(named.pk) if named else None,
            options=nested,
        )

    values = list(row.labels)
    if not row.is_ordered:
        values.sort(key=lambda value: held[row.key, value], reverse=True)
    children = defaultdict(list)
    for value in values:
        if row.parents.get(value) in row.labels:
            children[row.parents[value]].append(value)
    nested = {child for rows in children.values() for child in rows}
    options = [
        option(value)
        for value in values
        if value not in nested
        and (
            counts[row.key, value]
            or value in chosen
            or any(child in chosen for child in children[value])
        )
    ]
    if row.is_single:
        options.insert(
            0,
            FacetOption(
                value="",
                label=f"Any {row.label.lower()}",
                count=total,
                is_selected=not chosen,
            ),
        )
    return Facet(key=row.key, label=row.label, options=options, is_single=row.is_single)


def _read_photos(*, filters: Sequence[_Filter]) -> dict[int, Photo]:
    """Return a small photo for each value that has a page, by the value's id."""
    pages = get_value_collections(
        values=[value for row in filters for value in row.values.values()]
    )
    photos = {pk: get_page_photo(page=page) for pk, page in pages.items()}
    return {pk: photo for pk, photo in photos.items() if photo is not None}


def _wider(*, result: ProductList, totals: Mapping[str, int]) -> list[WiderList]:
    """Return up to WIDER_LISTS lists with one filter less, the longest first.

    One that has no filter left is the whole page, which "Clear all" opens.
    """
    lists = []
    for left_out in result.selected_facets:
        others = [facet for facet in result.selected_facets if facet is not left_out]
        if others and totals[left_out.key] > result.total:
            lists.append(
                WiderList(
                    labels=[
                        option.label
                        for facet in others
                        for option in facet.selected_options
                    ],
                    selected={
                        key: values
                        for key, values in result.selected.items()
                        if key != left_out.key
                    },
                    total=totals[left_out.key],
                )
            )
    lists.sort(key=lambda row: row.total, reverse=True)
    return lists[:WIDER_LISTS]
