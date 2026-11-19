import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import reduce
from operator import and_, or_

from django.conf import settings
from django.contrib.postgres.search import (
    CombinedLexeme,
    Lexeme,
    SearchQuery,
    SearchQueryCombinable,
    SearchRank,
    SearchVector,
    TrigramWordSimilarity,
)
from django.db.models import (
    Count,
    F,
    Func,
    Max,
    Min,
    Prefetch,
    Q,
    QuerySet,
    TextField,
    Value,
)
from django.db.models.functions import Greatest

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductVariant,
    VariantAttributeValue,
)

DEFAULT_SORT = "newest"
SORTS = {
    "newest": ("-published_at", "-pk"),
    "price": (F("min_price").asc(nulls_last=True), "pk"),
    "-price": (F("min_price").desc(nulls_last=True), "-pk"),
}
MATERIAL_SLUG = "material"
SIZE_RANGES = ((0, 40), (40, 70), (70, 120), (120, 200), (200, None))
PRICE_RANGES = (
    (0, 100),
    (100, 250),
    (250, 500),
    (500, 1000),
    (1000, 2500),
    (2500, None),
)
RESERVED_KEYS = frozenset({"size", "price", "sort", "page", "q"})
SEARCH_CONFIG = "english"
TYPING_CONFIG = "simple"
SEARCH_MAX_WORDS = 8
CLOSE_MATCH_MIN_LETTERS = 4
CLOSE_MATCH_SIMILARITY = 0.5
SEARCH_DEFAULT_SORT = "relevance"
SEARCH_SORTS = {
    SEARCH_DEFAULT_SORT: (F("rank").desc(), "-published_at", "-pk"),
    **SORTS,
}
WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True, slots=True)
class ProductAttribute:
    """One attribute of a product with the values it has."""

    attribute: Attribute
    values: list[AttributeValue]


@dataclass(frozen=True, slots=True)
class ProductDetail:
    """What a product page shows: the variants, the one shown, its images and facts.

    variant is None only when the product has no variants left. attributes holds
    the product's values and the shown variant's, grouped per attribute.
    """

    product: Product
    variants: list[ProductVariant]
    variant: ProductVariant | None
    images: list[ProductImage]
    attributes: list[ProductAttribute]

    @property
    def gallery(self) -> list[ProductImage]:
        """The styled photos, or every photo when none is styled."""
        return [image for image in self.images if image.is_styled] or self.images

    @property
    def cutout(self) -> ProductImage | None:
        """The first photo on a plain background, if there is one."""
        return next((image for image in self.images if not image.is_styled), None)

    @property
    def materials(self) -> list[AttributeValue]:
        """The values of the material attribute."""
        return next(
            (
                row.values
                for row in self.attributes
                if row.attribute.slug == MATERIAL_SLUG
            ),
            [],
        )


@dataclass(frozen=True, slots=True)
class FacetOption:
    """One choice of a facet and how many products picking it would show."""

    value: str
    label: str
    count: int
    is_selected: bool


@dataclass(frozen=True, slots=True)
class Facet:
    """One filter of a product grid: an attribute, the size or the price."""

    key: str
    label: str
    options: list[FacetOption]

    @property
    def selected_count(self) -> int:
        """Number of selected options."""
        return sum(option.is_selected for option in self.options)


@dataclass(frozen=True, slots=True)
class CategoryLink:
    """A category in a branch bar with the number of published products in it."""

    category: Category
    count: int
    is_current: bool


@dataclass(frozen=True, slots=True)
class CategoryBranches:
    """A top-level category, its subcategories and its product count.

    root is None for the whole catalogue, whose links are the top-level categories.
    """

    root: Category | None
    links: list[CategoryLink]
    total: int


@dataclass(frozen=True, slots=True)
class ProductSearch:
    """The published products found for a query.

    products is a list_products queryset with rank as an alias, so SEARCH_SORTS can
    order it while counts and facets never compute rank. is_close is True when no
    product matched every word and similar-looking products came instead.
    """

    products: QuerySet[Product]
    is_close: bool


@dataclass(frozen=True, slots=True)
class _Choice:
    """One option of a facet with the product filter it stands for."""

    value: str
    label: str
    condition: Q


@dataclass(frozen=True, slots=True)
class _Definition:
    """A facet before counting: its key, label and choices."""

    key: str
    label: str
    choices: list[_Choice]


def list_products(
    *, category: Category | None = None, sort: str = DEFAULT_SORT
) -> QuerySet[Product]:
    """Return the published products for product cards as an unevaluated queryset.

    Use for every storefront grid; paginate, slice or filter the result further.

    Args:
        category: Limit to this category and its active subcategories.
        sort: A key of SORTS.

    Returns:
        Products annotated with min_price, their lowest variant price, and size_mm,
        their largest dimension, with images prefetched and the material values
        prefetched as materials.

    Raises:
        KeyError: when sort is not a key of SORTS.
    """
    products = Product.objects.filter(is_published=True)
    if category is not None:
        products = products.filter(
            category_id__in=_category_branch_ids(category=category)
        )
    return (
        products.annotate(
            min_price=Min("variants__price"),
            size_mm=Greatest(
                Max("variants__height_mm"),
                Max("variants__width_mm"),
                Max("variants__depth_mm"),
            ),
        )
        .prefetch_related(
            "images",
            Prefetch(
                "attribute_values",
                queryset=AttributeValue.objects.filter(attribute__slug=MATERIAL_SLUG),
                to_attr="materials",
            ),
        )
        .order_by(*SORTS[sort])
    )


def filter_products(
    *, products: QuerySet[Product], selected: Mapping[str, Sequence[str]]
) -> QuerySet[Product]:
    """Narrow products to those matching the selected facet values.

    Use on list_products with the query string of a grid page; values of one facet
    widen the result, facets narrow it. Keys that are no facet are ignored.

    Args:
        products: Queryset from list_products.
        selected: Facet key to the chosen values: an attribute slug to value slugs,
            or size and price to range values such as "40-70" and "2500-".

    Returns:
        The filtered queryset, still unevaluated.
    """
    ranges = {definition.key: definition for definition in _range_definitions()}
    slugs = [key for key in selected if key not in RESERVED_KEYS]
    attributes = set(
        Attribute.objects.filter(is_filterable=True, slug__in=slugs).values_list(
            "slug", flat=True
        )
        if slugs
        else ()
    )
    for key, values in selected.items():
        if key in ranges:
            conditions = [
                choice.condition
                for choice in ranges[key].choices
                if choice.value in values
            ]
            if conditions:
                products = products.filter(reduce(or_, conditions))
        elif key in attributes and values:
            products = products.filter(
                pk__in=ProductAttributeValue.objects.filter(
                    value__attribute__slug=key, value__slug__in=values
                ).values("product_id")
            )
    return products


def get_product_facets(
    *, products: QuerySet[Product], selected: Mapping[str, Sequence[str]]
) -> list[Facet]:
    """Return the facets of a product grid with a count for every option.

    Use beside filter_products to render the filters of a grid page. A count tells
    how many products the option would show with the other facets applied, so the
    options of a facet stay comparable while some of them are selected.

    Args:
        products: Unfiltered queryset from list_products.
        selected: Facet key to the chosen values, as for filter_products.

    Returns:
        A facet per filterable attribute with values on these products, then size
        and price. Only product-level attribute values are read; variant-level ones
        would join in _attribute_definitions.
    """
    definitions = [
        *_attribute_definitions(products=products, selected=selected),
        *_range_definitions(),
    ]
    chosen = {
        definition.key: [
            choice
            for choice in definition.choices
            if choice.value in selected.get(definition.key, ())
        ]
        for definition in definitions
    }

    def pool(*, skipped: str = "") -> QuerySet[Product]:
        narrowed = products
        for key, choices in chosen.items():
            if choices and key != skipped:
                narrowed = narrowed.filter(
                    reduce(or_, (choice.condition for choice in choices))
                )
        return narrowed

    counts = _count_choices(
        products=pool(),
        definitions=[
            definition for definition in definitions if not chosen[definition.key]
        ],
    )
    for definition in definitions:
        if chosen[definition.key]:
            counts.update(
                _count_choices(
                    products=pool(skipped=definition.key), definitions=[definition]
                )
            )
    return [
        Facet(
            key=definition.key,
            label=definition.label,
            options=[
                FacetOption(
                    value=choice.value,
                    label=choice.label,
                    count=counts[definition.key, choice.value],
                    is_selected=choice in chosen[definition.key],
                )
                for choice in definition.choices
            ],
        )
        for definition in definitions
    ]


def get_category_branches(*, category: Category | None) -> CategoryBranches:
    """Return the top-level category above category with its subcategory bar.

    Use for the bar of a grid page; two queries.

    Args:
        category: Category the page shows; None for the whole catalogue.

    Returns:
        The root, a link per active subcategory of the root counting the published
        products in its branch, and the count of the whole root. The link leading
        to category is current. Without a category the links are the top-level
        categories and the total counts every published product.
    """
    categories = {row.pk: row for row in Category.objects.filter(is_active=True)}
    children = defaultdict(list)
    for row in categories.values():
        children[row.parent_id].append(row)
    direct = dict(
        Product.objects.filter(is_published=True)
        .values_list("category_id")
        .annotate(count=Count("pk"))
    )

    def branch(row: Category) -> list[Category]:
        rows = [row]
        for child in children[row.pk]:
            rows.extend(branch(child))
        return rows

    path = []
    current = category
    while current is not None and current not in path:
        path.append(current)
        current = categories.get(current.parent_id)
    root = path[-1] if path else None
    links = [
        CategoryLink(
            category=child,
            count=sum(direct.get(row.pk, 0) for row in branch(child)),
            is_current=child in path,
        )
        for child in children[root.pk if root else None]
    ]
    total = (
        sum(direct.get(row.pk, 0) for row in branch(root))
        if root
        else sum(direct.values())
    )
    return CategoryBranches(root=root, links=links, total=total)


def get_product_detail(
    *, product: Product, variant_id: int | None = None
) -> ProductDetail:
    """Collect a product's variants, the one to show, its images and attributes.

    Use in the product view once the published product is loaded; three queries.

    Args:
        product: Product to show.
        variant_id: Variant the visitor picked; None or an id of another product
            falls back to the default variant, then to the first one.

    Returns:
        A ProductDetail whose variants have product and product type loaded, as
        get_available_quantities needs; images are those tied to the shown variant
        or to no variant at all, and attributes follow the attribute order.
    """
    variants = list(
        ProductVariant.objects.filter(product=product).select_related(
            "product__product_type"
        )
    )
    variant = _shown_variant(variants=variants, variant_id=variant_id)
    images = list(
        ProductImage.objects.filter(
            Q(variants=None) | Q(variants=variant), product=product
        )
    )
    values = (
        AttributeValue.objects.filter(
            Q(
                pk__in=ProductAttributeValue.objects.filter(product=product).values(
                    "value_id"
                )
            )
            | Q(
                pk__in=VariantAttributeValue.objects.filter(variant=variant).values(
                    "value_id"
                )
            )
        )
        .select_related("attribute")
        .order_by(
            "attribute__sortable_order", "attribute__name", "sortable_order", "name"
        )
    )
    attributes = {}
    for value in values:
        attributes.setdefault(
            value.attribute_id, ProductAttribute(attribute=value.attribute, values=[])
        ).values.append(value)
    return ProductDetail(
        product=product,
        variants=variants,
        variant=variant,
        images=images,
        attributes=list(attributes.values()),
    )


def get_category_path(*, category: Category) -> list[Category]:
    """Return the category's ancestors from the root down, ending with itself.

    Use for breadcrumbs on the category and product pages; one query.

    Args:
        category: Category the path leads to.
    """
    categories = Category.objects.in_bulk()
    path = [category]
    parent = categories.get(category.parent_id)
    while parent is not None and parent not in path:
        path.append(parent)
        parent = categories.get(parent.parent_id)
    return path[::-1]


def search_words(query: str) -> list[str]:
    """Split query into its lowercase words of letters and digits, without repeats.

    Use to read what a visitor typed into a search box; at most SEARCH_MAX_WORDS
    words are kept.
    """
    return list(dict.fromkeys(WORD.findall(query.lower())))[:SEARCH_MAX_WORDS]


def search_products(*, query: str) -> ProductSearch:
    """Find the published products that match query.

    Use for the search page and the search panel. Every word must start a word of a
    product's name, category, parent category, material, subject or description;
    the last one, still being typed, may also start a stop word. When nothing
    matches, products whose name or indexed words look like the query, such as
    "bronse" for bronze, come back as close matches.

    Args:
        query: What the visitor typed.

    Returns:
        A ProductSearch over list_products, empty when query has no words.
    """
    products = list_products()
    words = search_words(query)
    if not words:
        return ProductSearch(products=_no_products(products=products), is_close=False)
    text_query = _text_query(words=words)
    if Product.objects.filter(is_published=True, search_vector=text_query).exists():
        return ProductSearch(
            products=products.filter(search_vector=text_query).alias(
                rank=SearchRank(F("search_vector"), text_query)
            ),
            is_close=False,
        )
    if len("".join(words)) < CLOSE_MATCH_MIN_LETTERS:
        return ProductSearch(products=_no_products(products=products), is_close=False)
    text = " ".join(words)
    indexed_words = Func(
        Func(F("search_vector"), function="tsvector_to_array"),
        Value(" "),
        function="array_to_string",
        output_field=TextField(),
    )
    return ProductSearch(
        products=products.alias(
            rank=Greatest(
                TrigramWordSimilarity(text, "name"),
                TrigramWordSimilarity(text, indexed_words),
            )
        ).filter(rank__gte=CLOSE_MATCH_SIMILARITY),
        is_close=True,
    )


def search_categories(*, query: str, limit: int) -> list[Category]:
    """Return the active categories whose name matches query, with parents loaded.

    Use beside search_products for the search panel's suggestions; words match as
    they do for products. The few category names are matched without an index.

    Args:
        query: What the visitor typed.
        limit: Most categories to return.
    """
    words = search_words(query)
    if not words:
        return []
    return list(
        Category.objects.filter(is_active=True)
        .alias(document=SearchVector("name", config=SEARCH_CONFIG))
        .filter(document=_text_query(words=words))
        .select_related("parent")[:limit]
    )


def _category_branch_ids(*, category: Category) -> list[int]:
    """Return the ids of the category and its active descendants."""
    children = defaultdict(list)
    rows = Category.objects.filter(is_active=True).values_list("pk", "parent_id")
    for pk, parent_id in rows:
        children[parent_id].append(pk)
    ids, pending = [], [category.pk]
    while pending:
        pk = pending.pop()
        ids.append(pk)
        pending.extend(children.pop(pk, []))
    return ids


def _attribute_definitions(
    *, products: QuerySet[Product], selected: Mapping[str, Sequence[str]]
) -> list[_Definition]:
    """Return a definition per filterable attribute used by products.

    A selected value stays a choice even when no product here has it, so it can
    still be removed.
    """
    wanted = Q(
        pk__in=ProductAttributeValue.objects.filter(product__in=products).values(
            "value_id"
        )
    )
    for key, slugs in selected.items():
        if key not in RESERVED_KEYS:
            wanted |= Q(attribute__slug=key, slug__in=slugs)
    values = (
        AttributeValue.objects.filter(wanted, attribute__is_filterable=True)
        .exclude(attribute__slug__in=RESERVED_KEYS)
        .select_related("attribute")
        .order_by(
            "attribute__sortable_order", "attribute__name", "sortable_order", "name"
        )
    )
    definitions = {}
    for value in values:
        definition = definitions.setdefault(
            value.attribute_id,
            _Definition(
                key=value.attribute.slug, label=value.attribute.name, choices=[]
            ),
        )
        definition.choices.append(
            _Choice(
                value=value.slug,
                label=value.name,
                condition=Q(
                    pk__in=ProductAttributeValue.objects.filter(value=value).values(
                        "product_id"
                    )
                ),
            )
        )
    return list(definitions.values())


def _range_definitions() -> list[_Definition]:
    """Return the size and price facets with their fixed ranges."""
    return [
        _Definition(
            key="size",
            label="Size",
            choices=_range_choices(
                field="size_mm", ranges=SIZE_RANGES, scale=10, unit="cm"
            ),
        ),
        _Definition(
            key="price",
            label="Price",
            choices=_range_choices(
                field="min_price",
                ranges=PRICE_RANGES,
                scale=1,
                unit=settings.STORE_CURRENCY,
            ),
        ),
    ]


def _range_choices(
    *,
    field: str,
    ranges: Sequence[tuple[int, int | None]],
    scale: int,
    unit: str,
) -> list[_Choice]:
    """Turn (low, high) pairs into choices on field; low counts in, high does not."""
    choices = []
    for low, high in ranges:
        condition = Q(**{f"{field}__gte": low * scale})
        if high is None:
            label = f"Over {low:,} {unit}"
        else:
            condition &= Q(**{f"{field}__lt": high * scale})
            label = f"{low:,} to {high:,} {unit}" if low else f"Under {high:,} {unit}"
        choices.append(
            _Choice(value=f"{low}-{high or ''}", label=label, condition=condition)
        )
    return choices


def _count_choices(
    *, products: QuerySet[Product], definitions: Sequence[_Definition]
) -> dict[tuple[str, str], int]:
    """Count the products matching every choice of definitions in one query."""
    keys = [
        (definition.key, choice.value, choice.condition)
        for definition in definitions
        for choice in definition.choices
    ]
    if not keys:
        return {}
    totals = products.aggregate(
        **{
            f"choice_{index}": Count("pk", filter=condition)
            for index, (_, _, condition) in enumerate(keys)
        }
    )
    return {
        (key, value): totals[f"choice_{index}"]
        for index, (key, value, _) in enumerate(keys)
    }


def _shown_variant(
    *, variants: list[ProductVariant], variant_id: int | None
) -> ProductVariant | None:
    """Pick the variant with that id, else the default one, else the first."""
    for variant in variants:
        if variant.pk == variant_id:
            return variant
    for variant in variants:
        if variant.is_default:
            return variant
    return variants[0] if variants else None


def _text_query(*, words: Sequence[str]) -> SearchQueryCombinable:
    """Match every word as a prefix, the last one also before stemming."""
    *typed, last = words
    whole = SearchQuery(_prefixes(words=words), config=SEARCH_CONFIG)
    typing = SearchQuery(Lexeme(last, prefix=True), config=TYPING_CONFIG)
    if typed:
        typing = SearchQuery(_prefixes(words=typed), config=SEARCH_CONFIG) & typing
    return whole | typing


def _prefixes(*, words: Sequence[str]) -> Lexeme | CombinedLexeme:
    """Join the words as prefix lexemes that must all match."""
    return reduce(and_, (Lexeme(word, prefix=True) for word in words))


def _no_products(*, products: QuerySet[Product]) -> QuerySet[Product]:
    """Return an empty products queryset that can still be ordered by rank."""
    return products.alias(rank=Value(0.0)).none()
