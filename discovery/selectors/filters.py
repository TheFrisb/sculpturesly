from collections import Counter
from collections.abc import Collection as Container
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from math import ceil, floor

from django.contrib.postgres.expressions import ArraySubquery
from django.db.models import OuterRef, Q, QuerySet

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    Product,
    ProductAttributeValue,
)
from catalog.selectors import (
    KIND_SLUG,
    get_category_branch_ids,
    get_value_collection_ids,
)
from discovery.selectors.pages import (
    SUBJECT_KEY,
    Page,
    Photo,
    get_page_photo,
    is_subject_page,
    list_page_products,
)
from discovery.selectors.ranges import (
    CURRENCY_SIGN,
    LARGEST_END,
    PRICE_KEY,
    RANGE_KEYS,
    SIZE_KEY,
    Span,
    get_bounds,
    get_centimetres,
    get_span_label,
    get_spans_condition,
    list_price_spans,
    list_size_spans,
    read_span,
)
from suppliers.selectors import annotate_sold_out

CATEGORY_KEY = "category"
KIND_KEY = KIND_SLUG
STYLE_KEY = "style"
COLOUR_KEY = "colour"
MATERIAL_KEY = "material"
OUTDOORS_KEY = "outdoors"
SOLD_AS_KEY = "sold-as"
RANGE_FIELDS = {key: (f"{key}-from", f"{key}-to") for key in RANGE_KEYS}
RESERVED_KEYS = frozenset(
    {CATEGORY_KEY, *RANGE_KEYS, "stock", "sort", "page", "q", "all"}
).union(*RANGE_FIELDS.values())
FILTER_ORDER = (
    PRICE_KEY,
    SIZE_KEY,
    COLOUR_KEY,
    SUBJECT_KEY,
    MATERIAL_KEY,
    KIND_KEY,
    CATEGORY_KEY,
    SOLD_AS_KEY,
    STYLE_KEY,
    OUTDOORS_KEY,
)
GIVE_UP_ORDER = (
    COLOUR_KEY,
    STYLE_KEY,
    OUTDOORS_KEY,
    MATERIAL_KEY,
    SOLD_AS_KEY,
    SIZE_KEY,
    PRICE_KEY,
    KIND_KEY,
    CATEGORY_KEY,
    SUBJECT_KEY,
)
FILTER_LABELS = {KIND_KEY: "Type"}
FILTER_NOTES = {
    SIZE_KEY: "The longest side of the piece.",
    SUBJECT_KEY: "What a piece shows. One piece can have several subjects.",
    CATEGORY_KEY: "Each piece stands in one category only.",
    STYLE_KEY: "Pieces without a clear style are left out.",
    OUTDOORS_KEY: "Pieces for all year also fit under a roof. Pieces that say nothing "
    "about outdoors are left out.",
}
FILTER_NOUNS = {CATEGORY_KEY: "categories", KIND_KEY: "types"}
ALL_YEAR = "all-year"
UNDER_A_ROOF = "only-under-a-roof"
OPTION_LABELS = {
    (OUTDOORS_KEY, ALL_YEAR): "Outdoors all year",
    (OUTDOORS_KEY, UNDER_A_ROOF): "Outdoors under a roof",
}
OPTION_HINTS = {
    (SIZE_KEY, "0-20"): "a coffee mug is 10 cm",
    (SIZE_KEY, "20-30"): "a wine bottle is 30 cm",
    (SIZE_KEY, "80-150"): "a dining chair is 90 cm",
    (SIZE_KEY, "150-"): "a room door is 203 cm",
    (CATEGORY_KEY, "women"): "without dancers and goddesses",
}
ALSO_TAKES = {(OUTDOORS_KEY, UNDER_A_ROOF): (ALL_YEAR,)}
FACET_MIN_PRODUCTS = 15
FACET_MIN_COVERAGE = 0.25
FACET_MIN_OPTIONS = 2
SOLD_AS_MIN_PRODUCTS = 5
SOLD_AS_MIN_SHARE = 0.1
OPTION_MIN_PRODUCTS = 3
OPTION_MAX_SHARE = 0.9
FIRST_OPTIONS = 8
SPARE_OPTIONS = 2
SUMMARY_OPTIONS = 6
FEW_PRODUCTS = 8
WIDER_LISTS = 3


@dataclass(frozen=True, slots=True)
class FacetOption:
    """A choice of a filter, with the number of pieces in stock that it would show.

    name says what it is away from its filter, as on a chip: "Size 20 to 30 cm". hint is
    a few words beside it and may be empty. One that is not is_first shows once a
    visitor opens all options.
    """

    value: str
    label: str
    name: str
    count: int
    is_selected: bool
    hint: str = ""
    is_first: bool = True
    photo: Photo | None = None


@dataclass(frozen=True, slots=True)
class OptionGroup:
    """Options under one heading, such as Animals. The heading may be empty."""

    name: str
    options: list[FacetOption]


@dataclass(frozen=True, slots=True)
class RangeFields:
    """The fields From and To of a filter, and the ends of what the list holds.

    low and high stand in the fields: the choice in effect when a visitor typed it or no
    option has it. lowest and highest are those of the pieces in stock.
    """

    low: str
    high: str
    lowest: int
    highest: int

    @property
    def currency(self) -> str:
        """Return the sign before an amount of money."""
        return CURRENCY_SIGN


@dataclass(frozen=True, slots=True)
class Facet:
    """A filter of a product list. One with is_single takes one choice.

    note explains it in a line and may be empty. A price and a size have fields, and own
    is the range in effect that is none of the options.
    """

    key: str
    label: str
    groups: list[OptionGroup]
    is_single: bool = False
    note: str = ""
    fields: RangeFields | None = None
    own: FacetOption | None = None

    @property
    def options(self) -> list[FacetOption]:
        """Return the options of all groups in their order."""
        return [option for group in self.groups for option in group.options]

    @property
    def selected_options(self) -> list[FacetOption]:
        """Return the choices in effect, without "Any price"."""
        if self.own is not None:
            return [self.own]
        return [row for row in self.options if row.is_selected and row.value]

    @property
    def summary(self) -> str:
        """Return the choices in effect in one line, or else what can be chosen."""
        rows = self.selected_options
        if not rows:
            rows = [row for row in self.options if row.value][:SUMMARY_OPTIONS]
        return ", ".join(row.label for row in rows)

    @property
    def has_photos(self) -> bool:
        """Return whether an option has a photo."""
        return any(row.photo is not None for row in self.options)

    @property
    def all_label(self) -> str:
        """Return the label that opens all options, empty when they show at once."""
        options = self.options
        if all(row.is_first for row in options):
            return ""
        return f"Show all {len(options)} {get_option_noun(key=self.key)}"


@dataclass(frozen=True, slots=True)
class WiderList:
    """The list that is left when one filter is taken off.

    removed names the choices of that filter, such as "Dogs" and "Cats".
    """

    key: str
    removed: list[str]
    selected: dict[str, list[str]]
    total: int


@dataclass(frozen=True, slots=True)
class Piece:
    """What the filters read of a product: the options it has, by filter key."""

    pk: int
    options: dict[str, set[str]]
    price: Decimal | None
    size_mm: int | None
    is_sold_out: bool
    is_out_of_collections: bool


@dataclass(frozen=True, slots=True)
class ProductList:
    """The products of a page after its filters, and what can still be chosen.

    total counts the products in stock, and sold_out the others that fit; products holds
    both. pieces are the products before any filter, in the order of the page. labels
    names every option they can have, also of filters that are not offered, and headings
    what some of them stand under, such as Animals. selected holds the choices in effect
    by filter key; removed names the ones no product of the page has, which were taken
    off. wider is filled while fewer than FEW_PRODUCTS are in stock. categories are the
    ones the filter Category was made from. fitting are the ids of products, those in
    stock first and each part in the order of list_products. A list that was not counted
    has only the first six fields.
    """

    products: QuerySet[Product]
    total: int
    sold_out: int
    selected: dict[str, list[str]]
    labels: dict[str, dict[str, str]]
    headings: dict[str, dict[str, str]]
    facets: list[Facet] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    wider: list[WiderList] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)
    categories: Sequence[Category] = ()
    fitting: list[int] = field(default_factory=list)

    @property
    def selected_facets(self) -> list[Facet]:
        """Return the filters with a choice."""
        return [facet for facet in self.facets if facet.selected_options]


@dataclass(frozen=True, slots=True)
class _Filter:
    """A filter before counting: the label of each option in order.

    headings names what an option stands under. themes are the options that hold others:
    they are not offered, but an address can choose one. steps are the ranges worth
    choosing of a price or a size. values holds the id of each attribute value, and
    categories what has a photo of its own. One that
    is_spare is not offered on this page, and only shows a choice that came along from
    another one.
    """

    key: str
    label: str
    labels: dict[str, str] = field(default_factory=dict)
    headings: dict[str, str] = field(default_factory=dict)
    themes: frozenset[str] = frozenset()
    steps: tuple[str, ...] = ()
    values: dict[str, int] = field(default_factory=dict)
    categories: dict[str, Category] = field(default_factory=dict)
    is_spare: bool = False

    @property
    def offered_labels(self) -> dict[str, str]:
        """Return the label of each option without the themes."""
        return {
            value: label
            for value, label in self.labels.items()
            if value not in self.themes
        }


def get_product_list(
    *,
    products: QuerySet[Product],
    selected: Mapping[str, Sequence[str]],
    categories: Sequence[Category] = (),
    typed: Container[str] = (),
    is_counted: bool = True,
) -> ProductList:
    """Filter the products of a page and count what every other choice would show.

    Options of one filter are alternatives, and all filters must fit. A count applies
    the choices of the other filters but not those of its own. Every number counts the
    pieces in stock; the sold-out ones that fit are counted apart.

    A page of FACET_MIN_PRODUCTS, sold out or not, is offered the filters that divide
    it: FACET_MIN_COVERAGE of the pieces in stock have a value, and FACET_MIN_OPTIONS of
    the options hold OPTION_MIN_PRODUCTS each. An option that holds OPTION_MAX_SHARE of
    the pieces is left out, as choosing it changes nothing. All of this is judged before
    any choice, so the filters stay the same while a visitor chooses. What is selected
    always stays, so it can be taken off, unless every product of the page has it.

    Args:
        products: Unfiltered queryset from list_products.
        selected: Chosen options by filter key: "price", "size", "category" or the slug
            of an attribute. Unknown keys and options are ignored. A price and a size
            take any range, such as "200-400".
        categories: The first level of the filter Category, for a page that has
            subcategories or mixes the themes. Without it the page offers the kind of
            piece instead. A choice of the other one still counts, as a link from
            another page can bring it.
        typed: The keys among "price" and "size" of which a visitor typed the ends.
        is_counted: Whether to count what the filters offer. The next cards of a list
            do without, which takes a fraction of the time. A choice that no product
            has is then not taken off, and leaves nothing.

    Returns:
        The list. Its filters stand in FILTER_ORDER, those of attributes that it does
        not name last. The category comes after all of them on a theme, whose pictures
        ask the same.
    """
    filters = _read_filters(categories=categories, selected=selected)
    known = _read_known(filters=filters, selected=selected)
    if not is_counted:
        return _get_uncounted(products=products, filters=filters, known=known)
    pieces = _read_pieces(products=products, filters=filters)
    filters = [
        _add_spans(row=row, pieces=pieces, chosen=known.get(row.key, ()))
        if row.key in RANGE_KEYS
        else row
        for row in filters
    ]
    chosen, removed = _read_choices(
        filters=filters, pieces=pieces, known=known, typed=typed
    )
    in_stock = [piece for piece in pieces if not piece.is_sold_out]
    held = _count_own(pieces=in_stock)
    labels = {row.key: row.offered_labels for row in filters}
    headings = {row.key: row.headings for row in filters}
    filters = _offered(
        filters=filters,
        pieces=in_stock,
        held=held,
        chosen=chosen,
        is_long=len(pieces) >= FACET_MIN_PRODUCTS,
    )
    counts: Counter[tuple[str, str]] = Counter()
    freed: Counter[str] = Counter()
    matching = []
    gone = []
    for piece in pieces:
        failed = [
            key for key, options in chosen.items() if not options & piece.options[key]
        ]
        if not failed:
            (gone if piece.is_sold_out else matching).append(piece.pk)
        if piece.is_sold_out or len(failed) > 1:
            continue
        for key, options in piece.options.items():
            if not failed or failed == [key]:
                counts.update((key, option) for option in options)
        freed.update(failed)
    total = len(matching)
    fitting = [*matching, *gone]
    totals = {key: total + freed[key] for key in chosen}
    photos = _read_photos(filters=filters)
    facets = [
        _facet(
            row=row,
            pieces=in_stock,
            held=held,
            counts=counts,
            chosen=chosen.get(row.key, set()),
            total=totals.get(row.key, total),
            photos=photos,
            is_typed=row.key in typed,
        )
        for row in filters
    ]
    result = ProductList(
        products=products.filter(pk__in=fitting) if chosen else products,
        total=total,
        sold_out=len(gone),
        facets=facets,
        selected={
            facet.key: [option.value for option in facet.selected_options]
            for facet in facets
            if facet.selected_options
        },
        removed=removed,
        pieces=pieces,
        categories=categories,
        fitting=fitting,
        labels=labels,
        headings=headings,
    )
    if chosen and total < FEW_PRODUCTS:
        return replace(result, wider=_wider(result=result, totals=totals))
    return result


def get_page_list(
    *,
    page: Page | None,
    selected: Mapping[str, Sequence[str]],
    typed: Container[str] = (),
    is_counted: bool = True,
) -> ProductList:
    """Return get_product_list for a page of pieces, or for all pieces without one.

    A theme is filtered by its subcategories and a subcategory by the kind of piece.
    So is the page of a subject; every other page mixes the themes and is filtered by
    the subcategories of all of them.
    """
    return get_product_list(
        products=list_page_products(page=page),
        selected=selected,
        categories=get_first_categories(page=page),
        typed=typed,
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
    return products.filter(
        *(
            get_choice_condition(key=key, options=options)
            for key, options in selected.items()
        )
    )


def get_choice_condition(*, key: str, options: Iterable[str]) -> Q:
    """Return the condition on list_products that a piece has one of the options."""
    if key in RANGE_KEYS:
        spans = [read_span(option=option) for option in options]
        return get_spans_condition(key=key, spans=[row for row in spans if row])
    if key == CATEGORY_KEY:
        chosen = Category.objects.filter(slug__in=options, is_active=True)
        ids = get_category_branch_ids(category_ids=chosen.values_list("pk", flat=True))
        return Q(category_id__in=ids)
    slugs = {
        slug
        for option in options
        for slug in (option, *ALSO_TAKES.get((key, option), ()))
    }
    holding = ProductAttributeValue.objects.filter(
        value__attribute__slug=key, value__slug__in=slugs
    )
    return Q(pk__in=holding.values("product"))


def get_first_categories(*, page: Page | None = None) -> list[Category]:
    """Return the first level of the filter Category on a page, empty without it.

    Without a page it is that of all pieces and of search results.
    """
    if isinstance(page, Category):
        return list(page.children.filter(is_active=True).select_related("cover"))
    if page is not None and is_subject_page(page=page):
        return []
    return list(
        Category.objects.filter(parent=None, is_active=True).select_related("cover")
    )


def get_option_noun(*, key: str) -> str:
    """Return what the options of a filter are, such as "subjects"."""
    return FILTER_NOUNS.get(key, f"{key}s")


def is_rest(*, label: str) -> bool:
    """Return whether an option is what is left of its kind, such as Other birds."""
    return label.split()[0] == "Other"


def _get_uncounted(
    *,
    products: QuerySet[Product],
    filters: Sequence[_Filter],
    known: Mapping[str, list[str]],
) -> ProductList:
    """Return a list with its two totals and nothing to choose."""
    left = filter_products(products=products, selected=known)
    stock = annotate_sold_out(products=left).order_by()
    totals = Counter(stock.values_list("is_sold_out", flat=True))
    return ProductList(
        products=left,
        total=totals[False],
        sold_out=totals[True],
        selected=dict(known),
        labels={row.key: row.offered_labels for row in filters},
        headings={row.key: row.headings for row in filters},
    )


def _read_filters(
    *, categories: Sequence[Category], selected: Container[str]
) -> list[_Filter]:
    """Return every filter with all its options, before a product is counted.

    A page has the filter Category or the kind of piece. The other one is spare, and
    Category is read only when it is among selected.
    """
    attributes: dict[str, _Filter] = {}
    for pk, slug, name, group, key, attribute in (
        AttributeValue.objects.filter(attribute__is_filterable=True)
        .exclude(attribute__slug__in=RESERVED_KEYS)
        .order_by(
            "attribute__sortable_order", "attribute__name", "sortable_order", "name"
        )
        .values_list(
            "pk", "slug", "name", "group", "attribute__slug", "attribute__name"
        )
    ):
        row = attributes.setdefault(
            key, _Filter(key=key, label=FILTER_LABELS.get(key, attribute))
        )
        row.labels[slug] = OPTION_LABELS.get((key, slug), name)
        row.values[slug] = pk
        if key == SUBJECT_KEY:
            row.headings[slug] = group
    filters = [
        _Filter(key=PRICE_KEY, label="Price"),
        _Filter(key=SIZE_KEY, label="Size"),
        *attributes.values(),
    ]
    if categories:
        filters = [replace(row, is_spare=row.key == KIND_KEY) for row in filters]
        filters.append(_category_filter(categories=categories))
    elif CATEGORY_KEY in selected:
        category = _category_filter(categories=get_first_categories())
        filters.append(replace(category, is_spare=True))
    is_theme = bool(categories) and categories[0].parent_id is not None
    return sorted(
        filters,
        key=lambda row: (
            is_theme and row.key == CATEGORY_KEY,
            _get_place(row.key, order=FILTER_ORDER),
        ),
    )


def _get_place(key: str, *, order: Sequence[str]) -> int:
    """Return the place of a key in an order, after all of it when it is not named."""
    return order.index(key) if key in order else len(order)


def _category_filter(*, categories: Sequence[Category]) -> _Filter:
    """Return the filter Category: the subcategories under the names of their themes.

    A category of the first level without subcategories is an option itself.
    """
    below = Category.objects.filter(is_active=True, parent__in=categories)
    children: dict[int | None, list[Category]] = {}
    for row in below.select_related("cover"):
        children.setdefault(row.parent_id, []).append(row)
    result = _Filter(
        key=CATEGORY_KEY,
        label="Category",
        themes=frozenset(row.slug for row in categories if row.pk in children),
    )
    for category in categories:
        for row in (category, *children.get(category.pk, ())):
            result.labels[row.slug] = row.name
            result.categories[row.slug] = row
            if row is not category:
                result.headings[row.slug] = category.name
    return result


def _read_pieces(
    *, products: QuerySet[Product], filters: Sequence[_Filter]
) -> list[Piece]:
    """Return the products of a page, in its order, with the options each has.

    Those of a price and a size are left empty.
    """
    category = next((row for row in filters if row.key == CATEGORY_KEY), None)
    places = _category_places(labels=category.labels) if category else {}
    options = {
        value_id: (row.key, slug)
        for row in filters
        for slug, value_id in row.values.items()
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
        for (key, option), others in ALSO_TAKES.items():
            if key in held and not held[key].isdisjoint(others):
                held[key].add(option)
        if category is not None:
            held[CATEGORY_KEY] = places.get(category_id, set())
        pieces.append(
            Piece(
                pk=pk,
                options=held,
                price=price,
                size_mm=size_mm,
                is_sold_out=is_sold_out,
                is_out_of_collections=is_left_out,
            )
        )
    return pieces


def _category_places(*, labels: Container[str]) -> dict[int, set[str]]:
    """Return the options of the filter Category by category id.

    A category under one that is no option itself counts for the nearest option above.
    """
    rows = Category.objects.filter(is_active=True)
    categories = {
        pk: (slug, parent_id)
        for pk, slug, parent_id in rows.values_list("pk", "slug", "parent_id")
    }
    places = {}
    for pk in categories:
        found: set[str] = set()
        seen = set()
        current = pk
        while current in categories and current not in seen:
            seen.add(current)
            slug, current = categories[current]
            if slug in labels:
                found.add(slug)
        places[pk] = found
    return places


def _add_spans(
    *, row: _Filter, pieces: Iterable[Piece], chosen: Iterable[str]
) -> _Filter:
    """Return the filter Price or Size with the ranges worth choosing and the chosen.

    The options of each piece are filled with the ranges that it lies in.
    """
    prices = [piece.price for piece in pieces if not piece.is_sold_out]
    sizes = [piece.size_mm for piece in pieces if not piece.is_sold_out]
    if row.key == PRICE_KEY:
        steps = list_price_spans(prices=[row for row in prices if row is not None])
    else:
        steps = list_size_spans(sizes=[row for row in sizes if row is not None])
    spans = {span.option: span for span in steps}
    names = tuple(spans)
    for option in chosen:
        if span := read_span(option=option):
            spans.setdefault(option, span)
    bounds = {
        option: get_bounds(key=row.key, span=span) for option, span in spans.items()
    }
    for piece in pieces:
        value = piece.price if row.key == PRICE_KEY else piece.size_mm
        if value is not None:
            piece.options[row.key].update(
                option for option, (low, high) in bounds.items() if low <= value <= high
            )
    labels = {
        option: get_span_label(key=row.key, span=span) for option, span in spans.items()
    }
    return replace(row, labels=labels, steps=names)


def _count(*, pieces: Iterable[Piece]) -> Counter[tuple[str, str]]:
    """Count the pieces under every option, by filter key and option."""
    return Counter(
        (key, option)
        for piece in pieces
        for key, options in piece.options.items()
        for option in options
    )


def _count_own(*, pieces: Sequence[Piece]) -> Counter[tuple[str, str]]:
    """Count the pieces under every option without those that it only takes as well.

    A piece for all year also fits under a roof. Counted there too, a page with nothing
    else would ask between two options that hold the same pieces.
    """
    counts = _count(pieces=pieces)
    for (key, option), others in ALSO_TAKES.items():
        counts[key, option] -= sum(
            not piece.options.get(key, set()).isdisjoint(others) for piece in pieces
        )
    return counts


def _read_known(
    *, filters: Sequence[_Filter], selected: Mapping[str, Sequence[str]]
) -> dict[str, list[str]]:
    """Return the choices that the filters have, by filter key.

    Of several prices the last one given counts.
    """
    known = {}
    for row in filters:
        given = selected.get(row.key, ())
        if row.key in RANGE_KEYS:
            spans = [read_span(option=option) for option in given]
            options = list(dict.fromkeys(span.option for span in spans if span))
            options = options[-1:] if row.key == PRICE_KEY else options
        else:
            options = [value for value in dict.fromkeys(given) if value in row.labels]
        if options:
            known[row.key] = options
    return known


def _read_choices(
    *,
    filters: Sequence[_Filter],
    pieces: Sequence[Piece],
    known: Mapping[str, Sequence[str]],
    typed: Container[str],
) -> tuple[dict[str, set[str]], list[str]]:
    """Return the choices in effect, and the labels of those that no piece here has.

    One that every piece has says nothing here and is left out, unless it was typed.
    """
    held = _count(pieces=pieces)
    chosen = {}
    removed = []
    for row in filters:
        options = known.get(row.key, ())
        kept = {
            value for value in options if row.key in RANGE_KEYS or held[row.key, value]
        }
        removed.extend(row.labels[value] for value in options if value not in kept)
        divides = any(not kept & piece.options[row.key] for piece in pieces)
        if kept and (divides or row.key in typed):
            chosen[row.key] = kept
    return chosen, removed


def _offered(
    *,
    filters: Sequence[_Filter],
    pieces: Sequence[Piece],
    held: Counter[tuple[str, str]],
    chosen: Mapping[str, set[str]],
    is_long: bool,
) -> list[_Filter]:
    """Return the filters that divide the page, with the options worth choosing.

    Args:
        pieces: Those in stock.
        held: What _count_own returned for them.
        is_long: Whether the page has enough pieces to filter.
    """
    most = OPTION_MAX_SHARE * len(pieces)
    offered = []
    for row in filters:
        picked = chosen.get(row.key, set())
        labels = {
            value: label
            for value, label in row.labels.items()
            if value in picked
            or (value in row.steps and held[row.key, value])
            or (
                row.key not in RANGE_KEYS
                and value not in row.themes
                and 0 < held[row.key, value] < most
            )
        }
        if picked or (
            is_long
            and not row.is_spare
            and _divides(row=replace(row, labels=labels), pieces=pieces, held=held)
        ):
            offered.append(replace(row, labels=labels))
    return offered


def _divides(
    *, row: _Filter, pieces: Sequence[Piece], held: Counter[tuple[str, str]]
) -> bool:
    """Return whether enough pieces have a value of a filter, and not all the same."""
    if row.key == PRICE_KEY:
        return bool(row.labels)
    if row.key == SIZE_KEY:
        known = sum(piece.size_mm is not None for piece in pieces)
        return bool(row.labels) and known >= FACET_MIN_COVERAGE * len(pieces)
    if row.key == SOLD_AS_KEY:
        found = sum(held[row.key, value] for value in row.labels)
        return found >= max(SOLD_AS_MIN_PRODUCTS, SOLD_AS_MIN_SHARE * len(pieces))
    covered = sum(bool(piece.options[row.key]) for piece in pieces)
    filled = sum(held[row.key, value] >= OPTION_MIN_PRODUCTS for value in row.labels)
    return covered >= FACET_MIN_COVERAGE * len(pieces) and filled >= FACET_MIN_OPTIONS


def _facet(
    *,
    row: _Filter,
    pieces: Sequence[Piece],
    held: Counter[tuple[str, str]],
    counts: Counter[tuple[str, str]],
    chosen: set[str],
    total: int,
    photos: Mapping[tuple[str, str], Photo],
    is_typed: bool,
) -> Facet:
    """Return a filter with its counted options.

    They come by the number of pieces before any choice, most first and the likes of
    "Other birds" last, under their headings, so that they keep their places while a
    visitor chooses. Of a long filter the first ones are those that still lead to a
    piece. A price and a size keep their own order.
    """

    def option(value: str, *, is_first: bool = True) -> FacetOption:
        label = row.labels[value]
        return FacetOption(
            value=value,
            label=label,
            name=_get_option_name(key=row.key, label=label),
            count=counts[row.key, value],
            is_selected=value in chosen,
            hint=OPTION_HINTS.get((row.key, value), ""),
            is_first=is_first,
            photo=photos.get((row.key, value)),
        )

    facet = Facet(
        key=row.key,
        label=row.label,
        groups=[],
        is_single=row.key == PRICE_KEY,
        note=FILTER_NOTES.get(row.key, ""),
    )
    if row.key in RANGE_KEYS:
        extra = [value for value in row.labels if value not in row.steps]
        own = extra[0] if len(extra) == len(chosen) == 1 else None
        shown = sorted(
            (value for value in row.labels if value != own), key=_get_span_place
        )
        options = [option(value) for value in shown]
        if facet.is_single:
            anything = f"Any {row.label.lower()}"
            options.insert(
                0,
                FacetOption(
                    value="",
                    label=anything,
                    name=anything,
                    count=total,
                    is_selected=not chosen,
                ),
            )
        ends = next(iter(chosen)) if own or (is_typed and len(chosen) == 1) else ""
        return replace(
            facet,
            groups=[OptionGroup(name="", options=options)],
            fields=_range_fields(key=row.key, pieces=pieces, option=ends),
            own=option(own) if own else None,
        )
    values = sorted(
        row.labels,
        key=lambda value: (is_rest(label=row.labels[value]), -held[row.key, value]),
    )
    first = set(values)
    if len(values) > FIRST_OPTIONS + SPARE_OPTIONS:
        useful = [value for value in values if counts[row.key, value]]
        first = {*(useful or values)[:FIRST_OPTIONS], *chosen}
    groups: dict[str, list[FacetOption]] = {}
    for value in values:
        heading = row.headings.get(value, "")
        groups.setdefault(heading, []).append(option(value, is_first=value in first))
    return replace(
        facet,
        groups=[OptionGroup(name=name, options=rows) for name, rows in groups.items()],
    )


def _range_fields(
    *, key: str, pieces: Iterable[Piece], option: str
) -> RangeFields | None:
    """Return the fields of a price or a size with a range in them, or empty ones.

    None when no piece in stock has a price or a size.
    """
    if key == PRICE_KEY:
        prices = [piece.price for piece in pieces if piece.price is not None]
        ends = [floor(min(prices)), ceil(max(prices))] if prices else []
    else:
        sizes = [piece.size_mm for piece in pieces if piece.size_mm is not None]
        found = (min(sizes), max(sizes)) if sizes else ()
        ends = [get_centimetres(size_mm=size) for size in found]
    if not ends:
        return None
    span = read_span(option=option)
    return RangeFields(
        low=str(span.low or "") if span else "",
        high=str(span.high or "") if span else "",
        lowest=ends[0],
        highest=ends[1],
    )


def _get_option_name(*, key: str, label: str) -> str:
    """Return the name of an option away from its filter."""
    if key == SIZE_KEY:
        return f"Size {label[0].lower()}{label[1:]}"
    if key == SOLD_AS_KEY:
        return f"Sold as a {label.lower()}"
    return label


def _get_span_place(option: str) -> tuple[int, int]:
    """Return the ends of a range, to sort by."""
    span = read_span(option=option) or Span(low=0, high=None)
    return span.low, span.high or LARGEST_END


def _read_photos(*, filters: Sequence[_Filter]) -> dict[tuple[str, str], Photo]:
    """Return a photo for each option that has a page, by filter key and option."""
    places = {
        value_id: (row.key, slug)
        for row in filters
        for slug, value_id in row.values.items()
    }
    ids = get_value_collection_ids(value_ids=places)
    pages = Collection.objects.select_related("cover").in_bulk(set(ids.values()))
    photos = {
        places[pk]: get_page_photo(page=pages[page_id]) for pk, page_id in ids.items()
    }
    for row in filters:
        for slug, category in row.categories.items():
            photos[row.key, slug] = get_page_photo(page=category)
    return {place: photo for place, photo in photos.items() if photo is not None}


def _wider(*, result: ProductList, totals: Mapping[str, int]) -> list[WiderList]:
    """Return the lists with one filter less that hold more, in GIVE_UP_ORDER.

    They are all of them while nothing fits, and else WIDER_LISTS of two filters or
    more: with one filter the whole page is a press away.
    """
    facets = result.selected_facets
    if result.total and len(facets) < 2:
        return []
    lists = [
        WiderList(
            key=facet.key,
            removed=[option.name for option in facet.selected_options],
            selected={
                key: values
                for key, values in result.selected.items()
                if key != facet.key
            },
            total=totals[facet.key],
        )
        for facet in facets
        if totals[facet.key] > result.total
    ]
    lists.sort(key=lambda row: _get_place(row.key, order=GIVE_UP_ORDER))
    return lists[:WIDER_LISTS] if result.total else lists
