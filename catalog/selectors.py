from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import reduce
from operator import or_

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.contrib.postgres.search import (
    SearchRank,
    SearchVector,
    TrigramWordSimilarity,
)
from django.db import connection, transaction
from django.db.models import (
    BigIntegerField,
    CharField,
    Count,
    F,
    Func,
    IntegerField,
    Max,
    Min,
    Prefetch,
    Q,
    QuerySet,
    Value,
)
from django.db.models.functions import MD5, Cast, Greatest
from django.utils.text import capfirst

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductTypeAttribute,
    ProductVariant,
    VariantAttributeValue,
)
from common.search import SEARCH_CONFIG, search_words, text_query

DEFAULT_SORT = "featured"
FEATURED = ("tier", MD5(Cast("pk", CharField())), "pk")
SORTS = {
    DEFAULT_SORT: FEATURED,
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
FACET_MIN_PRODUCTS = 15
FACET_MIN_COVERAGE = 0.3
FACET_MIN_OPTIONS = 2
OPTION_MIN_PRODUCTS = 3
OPTION_MAX_SHARE = 0.9
CLOSE_MATCH_MIN_LETTERS = 4
CLOSE_MATCH_SIMILARITY = 0.5
SEARCH_DEFAULT_SORT = "relevance"
SEARCH_SORTS = {
    SEARCH_DEFAULT_SORT: (F("rank").desc(), *FEATURED),
    **SORTS,
}


@dataclass(frozen=True, slots=True)
class ProductAttribute:
    """An attribute with the values a product has for it."""

    attribute: Attribute
    values: list[AttributeValue]


@dataclass(frozen=True, slots=True)
class ProductDetail:
    """Product page data: variants, the selected variant, images and attributes.

    variant is None only when the product has no variants. attributes merges the values
    of the product and the selected variant, grouped by attribute.
    """

    product: Product
    variants: list[ProductVariant]
    variant: ProductVariant | None
    images: list[ProductImage]
    attributes: list[ProductAttribute]

    @property
    def gallery(self) -> list[ProductImage]:
        """Return the photos shown on the product page, as get_gallery picks them."""
        return get_gallery(images=self.images)

    @property
    def cutout(self) -> ProductImage | None:
        """Return the first photo on a plain background, or None."""
        return next((image for image in self.images if not image.is_styled), None)

    @property
    def materials(self) -> list[AttributeValue]:
        """Return the values of the material attribute."""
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
    """A facet choice with the number of products it would show."""

    value: str
    label: str
    count: int
    is_selected: bool


@dataclass(frozen=True, slots=True)
class Facet:
    """A product grid filter: an attribute, the size or the price."""

    key: str
    label: str
    options: list[FacetOption]

    @property
    def selected_count(self) -> int:
        """Return the number of selected options."""
        return sum(option.is_selected for option in self.options)


@dataclass(frozen=True, slots=True)
class CategoryLink:
    """A category with the number of listed products in its branch."""

    category: Category
    count: int
    is_current: bool


@dataclass(frozen=True, slots=True)
class CategoryBranches:
    """A top-level category with links to its subcategories and its product count.

    root is None for the whole catalogue, whose links are the top-level categories.
    """

    root: Category | None
    links: list[CategoryLink]
    total: int


@dataclass(frozen=True, slots=True)
class ProductSearch:
    """Listed products matching a query.

    products is a list_products queryset with rank as an alias, so SEARCH_SORTS can
    order by it while counts and facets do not compute it. is_close is True when no
    product matched every word and products holds trigram matches instead.
    """

    products: QuerySet[Product]
    is_close: bool


@dataclass(frozen=True, slots=True)
class _Definition:
    """A facet before counting: its labels by option, and the filter of each range.

    ranges is empty for an attribute, whose options are the slugs of its values.
    """

    key: str
    label: str
    labels: dict[str, str]
    ranges: dict[str, Q]


def list_products(
    *,
    category: Category | None = None,
    sort: str = DEFAULT_SORT,
    with_adult: bool = False,
) -> QuerySet[Product]:
    """Return the published products for product cards as an unevaluated queryset.

    Args:
        category: Limit to this category and its active descendants.
        sort: A key of SORTS. The default, featured, puts tier 1 before tier 2
            before tier 3 and mixes the products of a tier in an order that is
            the same on every call.
        with_adult: Include products marked is_adult, which listings leave out.

    Returns:
        Products annotated with min_price and max_price over their variants, size_mm
        (largest dimension of any variant) and min_size_mm (longest side of the
        smallest variant). Images are prefetched, and material values are prefetched
        as materials.

    Raises:
        KeyError: when sort is not a key of SORTS.
    """
    products = Product.objects.filter(is_published=True)
    if not with_adult:
        products = products.filter(is_adult=False)
    if category is not None:
        products = products.filter(
            category_id__in=get_category_branch_ids(category_id=category.pk)
        )
    return (
        products.annotate(
            min_price=Min("variants__price"),
            max_price=Max("variants__price"),
            size_mm=Greatest(
                Max("variants__height_mm"),
                Max("variants__width_mm"),
                Max("variants__depth_mm"),
            ),
            min_size_mm=Min(
                Greatest(
                    "variants__height_mm",
                    "variants__width_mm",
                    "variants__depth_mm",
                )
            ),
        )
        .prefetch_related(
            "images",
            prefetch_materials(),
        )
        .order_by(*SORTS[sort])
    )


def prefetch_materials(path: str = "") -> Prefetch:
    """Return the prefetch that loads products' material values as materials.

    Args:
        path: Lookup from the queryset's model to the product, such as
            "variant__product__"; empty for products themselves.
    """
    return Prefetch(
        f"{path}attribute_values",
        queryset=AttributeValue.objects.filter(attribute__slug=MATERIAL_SLUG),
        to_attr="materials",
    )


def filter_products(
    *, products: QuerySet[Product], selected: Mapping[str, Sequence[str]]
) -> QuerySet[Product]:
    """Filter products by the selected facet values.

    Values of one facet combine with OR, facets with AND. Unknown keys are ignored.

    Args:
        products: Queryset from list_products.
        selected: Chosen values by facet key: value slugs by attribute slug, or ranges
            such as "40-70" and "2500-" for size and price.

    Returns:
        The filtered queryset, unevaluated.
    """
    ranges = {definition.key: definition.ranges for definition in _range_definitions()}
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
                condition for value, condition in ranges[key].items() if value in values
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

    A count applies the selections of the other facets but not those of its own. Only
    product-level attribute values are read, not variant-level ones.

    A facet is offered when it divides the products: there are FACET_MIN_PRODUCTS of
    them, FACET_MIN_COVERAGE of them have a value for it, and FACET_MIN_OPTIONS of its
    options hold OPTION_MIN_PRODUCTS each. An option that holds OPTION_MAX_SHARE of the
    products is left out, as choosing it changes nothing. All of this is judged before
    any selection, so the facets stay the same while a visitor chooses. What is selected
    always stays, so it can be deselected.

    Args:
        products: Unfiltered queryset from list_products.
        selected: Chosen values by facet key, as for filter_products.

    Returns:
        The price, the size, then the filterable attributes in their order. The values
        of an attribute follow their number of products. An option that would show no
        product is left out unless it is selected; a facet that has none left stays,
        without options.
    """
    definitions = [
        *_range_definitions(),
        *_attribute_definitions(products=products, selected=selected),
    ]
    counts = _count_options(products=products, definitions=definitions)
    definitions = _offered_definitions(
        definitions=definitions, counts=counts, products=products, selected=selected
    )
    chosen = {
        definition.key: values
        for definition in definitions
        if (
            values := [
                value
                for value in definition.labels
                if value in selected.get(definition.key, ())
            ]
        )
    }
    if chosen:
        counts = _count_options(
            products=filter_products(products=products, selected=chosen),
            definitions=[
                definition for definition in definitions if definition.key not in chosen
            ],
        )
    for definition in definitions:
        if definition.key in chosen:
            others = {
                key: values for key, values in chosen.items() if key != definition.key
            }
            counts |= _count_options(
                products=filter_products(products=products, selected=others),
                definitions=[definition],
            )
    facets = []
    for definition in definitions:
        picked = chosen.get(definition.key, ())
        options = [
            FacetOption(
                value=value,
                label=label,
                count=counts[definition.key, value],
                is_selected=value in picked,
            )
            for value, label in definition.labels.items()
            if counts[definition.key, value] or value in picked
        ]
        if not definition.ranges:
            options.sort(key=lambda option: option.count, reverse=True)
        facets.append(
            Facet(key=definition.key, label=definition.label, options=options)
        )
    return facets


def get_category_branches(*, category: Category | None) -> CategoryBranches:
    """Return the top-level category above category with links to its subcategories.

    Counts cover the listed products in the category and its active descendants:
    published and not adult, as list_products returns them. A subcategory without
    any is left out unless it is on the path of category.

    Args:
        category: Current category; None for the whole catalogue, which links the
            top-level categories and counts every listed product.
    """
    categories = {row.pk: row for row in Category.objects.filter(is_active=True)}
    children = defaultdict(list)
    for row in categories.values():
        children[row.parent_id].append(row)
    direct = dict(
        Product.objects.filter(is_published=True, is_adult=False)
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
    links = [link for link in links if link.count or link.is_current]
    total = (
        sum(direct.get(row.pk, 0) for row in branch(root))
        if root
        else sum(direct.values())
    )
    return CategoryBranches(root=root, links=links, total=total)


def get_product_detail(
    *, product: Product, variant_id: int | None = None
) -> ProductDetail:
    """Return a product's variants, selected variant, images and attributes.

    Args:
        variant_id: Requested variant; None or an id of another product selects the
            default variant, or the first one without a default.

    Returns:
        A ProductDetail whose variants have product and product type loaded, as
        get_available_quantities requires. Images are those of the selected variant
        or of no variant.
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


def get_gallery(*, images: list[ProductImage]) -> list[ProductImage]:
    """Return the styled photos among images, or all of them when none is styled."""
    return [image for image in images if image.is_styled] or images


def get_exact_names(*, values: Sequence[AttributeValue]) -> list[str]:
    """Return the names of values without those that another one says more exactly.

    A piece in cameo glass has the values Glass and Cameo glass, so that both filters
    find it; only the second says what it is made of. A name that joins two things,
    such as Lions & big cats, says nothing more exactly.
    """
    names = [value.name for value in values]
    exact = [name.lower() for name in names if "&" not in name]
    return [
        name
        for name in names
        if not any(other.endswith(f" {name.lower()}") for other in exact)
    ]


def get_product_title(
    *, name: str, materials: Sequence[AttributeValue], path: Sequence[Category]
) -> str:
    """Return the name with material and noun, such as "Diana · Bronze statue".

    The noun is that of the nearest category on path that has one. The material and the
    noun are each omitted when the name already contains them.

    Args:
        path: Category path from the root down, as get_category_path returns.
    """
    words = name.lower()
    material = " and ".join(get_exact_names(values=materials)).lower()
    noun = next((row.noun.lower() for row in reversed(path) if row.noun), "")
    kind = " ".join(part for part in (material, noun) if part and part not in words)
    return f"{name} · {capfirst(kind)}" if kind else name


def get_category_path(*, category: Category) -> list[Category]:
    """Return the category's ancestors from the root down, ending with itself."""
    categories = Category.objects.in_bulk()
    path = [category]
    parent = categories.get(category.parent_id)
    while parent is not None and parent not in path:
        path.append(parent)
        parent = categories.get(parent.parent_id)
    return path[::-1]


def get_active_category_path(*, category: Category) -> list[Category]:
    """Return get_category_path without the inactive categories."""
    return [row for row in get_category_path(category=category) if row.is_active]


def get_category_branch_ids(*, category_id: int, only_active: bool = True) -> list[int]:
    """Return the ids of a category and its descendants.

    Args:
        only_active: Leave out inactive descendants and everything below them.
    """
    rows = Category.objects.values_list("pk", "parent_id")
    if only_active:
        rows = rows.filter(is_active=True)
    children = defaultdict(list)
    for pk, parent_id in rows:
        children[parent_id].append(pk)
    ids, pending = [], [category_id]
    while pending:
        pk = pending.pop()
        ids.append(pk)
        pending.extend(children.pop(pk, []))
    return ids


def get_default_variant(*, product: Product) -> ProductVariant | None:
    """Return the product's default variant, or its first one while it has none."""
    return (
        ProductVariant.objects.filter(product=product)
        .order_by("-is_default", "sortable_order", "pk")
        .first()
    )


def list_product_attributes(*, product_type_id: int) -> list[Attribute]:
    """Return the product attributes of a product type, in their order.

    The order on the product type comes first, then the attribute's own.
    """
    return [
        assignment.attribute
        for assignment in ProductTypeAttribute.objects.filter(
            product_type_id=product_type_id, scope=ProductTypeAttribute.Scope.PRODUCT
        )
        .select_related("attribute")
        .order_by("sortable_order", "attribute__sortable_order", "pk")
    ]


def search_products(*, query: str) -> ProductSearch:
    """Return the listed products that match query: published and not adult.

    Every word must prefix-match the search vector: name, category, parent category,
    filterable attribute values or description. The last word also matches unstemmed,
    so a partial word that equals a stop word still matches. Without a match, products
    whose name or search_words are trigram-similar to the query are returned as close
    matches.

    Args:
        query: Raw search text.

    Returns:
        A ProductSearch over list_products, empty when query has no words. Close
        matches are evaluated here: products is limited to their ids, and rank is
        their position, best first.
    """
    products = list_products()
    words = search_words(query)
    if not words:
        return ProductSearch(products=_no_products(products=products), is_close=False)
    matching = text_query(words=words)
    if Product.objects.filter(
        is_published=True, is_adult=False, search_vector=matching
    ).exists():
        return ProductSearch(
            products=products.filter(search_vector=matching).alias(
                rank=SearchRank(F("search_vector"), matching)
            ),
            is_close=False,
        )
    if len("".join(words)) < CLOSE_MATCH_MIN_LETTERS:
        return ProductSearch(products=_no_products(products=products), is_close=False)
    text = " ".join(words)
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('pg_trgm.word_similarity_threshold', %s, true)",
            [str(CLOSE_MATCH_SIMILARITY)],
        )
        close_ids = list(
            Product.objects.filter(
                Q(name__trigram_word_similar=text)
                | Q(search_words__trigram_word_similar=text),
                is_published=True,
                is_adult=False,
            )
            .alias(
                rank=Greatest(
                    TrigramWordSimilarity(text, "name"),
                    TrigramWordSimilarity(text, "search_words"),
                )
            )
            .filter(rank__gte=CLOSE_MATCH_SIMILARITY)
            .order_by(*SEARCH_SORTS[SEARCH_DEFAULT_SORT])
            .values_list("pk", flat=True)
        )
    place = Func(
        Value(close_ids, output_field=ArrayField(BigIntegerField())),
        F("pk"),
        function="array_position",
        output_field=IntegerField(),
    )
    return ProductSearch(
        products=products.filter(pk__in=close_ids).alias(rank=-place),
        is_close=True,
    )


def search_categories(*, query: str, limit: int) -> list[Category]:
    """Return the active categories whose name matches query, with parents loaded.

    The vector is computed per row, without an index, as there are few categories.
    """
    words = search_words(query)
    if not words:
        return []
    return list(
        Category.objects.filter(is_active=True)
        .alias(document=SearchVector("name", config=SEARCH_CONFIG))
        .filter(document=text_query(words=words))
        .select_related("parent")[:limit]
    )


def _attribute_definitions(
    *, products: QuerySet[Product], selected: Mapping[str, Sequence[str]]
) -> list[_Definition]:
    """Return a definition per filterable attribute used by products or selected.

    Selected values are always included, so they can be deselected.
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
                key=value.attribute.slug,
                label=value.attribute.name,
                labels={},
                ranges={},
            ),
        )
        definition.labels[value.slug] = value.name
    return list(definitions.values())


def _range_definitions() -> list[_Definition]:
    """Return the price and size facets with their fixed ranges."""
    return [
        _range_definition(
            key="price",
            label="Price",
            field="min_price",
            steps=PRICE_RANGES,
            scale=1,
            unit=settings.STORE_CURRENCY,
        ),
        _range_definition(
            key="size",
            label="Size",
            field="size_mm",
            steps=SIZE_RANGES,
            scale=10,
            unit="cm",
        ),
    ]


def _range_definition(
    *,
    key: str,
    label: str,
    field: str,
    steps: Sequence[tuple[int, int | None]],
    scale: int,
    unit: str,
) -> _Definition:
    """Return a facet with an option on field per (low, high) step, high exclusive."""
    labels = {}
    ranges = {}
    for low, high in steps:
        value = f"{low}-{high or ''}"
        ranges[value] = Q(**{f"{field}__gte": low * scale})
        if high is None:
            labels[value] = f"Over {low:,} {unit}"
        else:
            ranges[value] &= Q(**{f"{field}__lt": high * scale})
            labels[value] = (
                f"{low:,} to {high:,} {unit}" if low else f"Under {high:,} {unit}"
            )
    return _Definition(key=key, label=label, labels=labels, ranges=ranges)


def _offered_definitions(
    *,
    definitions: Sequence[_Definition],
    counts: Counter[tuple[str, str]],
    products: QuerySet[Product],
    selected: Mapping[str, Sequence[str]],
) -> list[_Definition]:
    """Return the definitions that divide products, with the options worth choosing.

    counts holds the products of every option before any selection. The size and the
    price are taken to cover every product.
    """
    total = products.count()
    covered = dict(
        ProductAttributeValue.objects.filter(product__in=products)
        .exclude(value__attribute__slug__in=RESERVED_KEYS)
        .values_list("value__attribute__slug")
        .annotate(Count("product", distinct=True))
    )
    offered = []
    for definition in definitions:
        picked = selected.get(definition.key, ())
        labels = {
            value: label
            for value, label in definition.labels.items()
            if value in picked
            or counts[definition.key, value] < OPTION_MAX_SHARE * total
        }
        filled = [
            value
            for value in labels
            if counts[definition.key, value] >= OPTION_MIN_PRODUCTS
        ]
        divides = (
            total >= FACET_MIN_PRODUCTS
            and covered.get(definition.key, total) >= FACET_MIN_COVERAGE * total
            and len(filled) >= FACET_MIN_OPTIONS
        )
        if divides or any(value in picked for value in labels):
            offered.append(replace(definition, labels=labels))
    return offered


def _count_options(
    *, products: QuerySet[Product], definitions: Sequence[_Definition]
) -> Counter[tuple[str, str]]:
    """Count the products under every option of definitions, by facet key and value."""
    counts = Counter()
    slugs = [definition.key for definition in definitions if not definition.ranges]
    if slugs:
        rows = (
            ProductAttributeValue.objects.filter(
                product__in=products, value__attribute__slug__in=slugs
            )
            .values_list("value__attribute__slug", "value__slug")
            .annotate(Count("pk"))
        )
        counts.update({(key, value): count for key, value, count in rows})
    ranges = {
        (definition.key, value): condition
        for definition in definitions
        for value, condition in definition.ranges.items()
    }
    if ranges:
        totals = products.aggregate(
            **{
                f"range_{index}": Count("pk", filter=condition)
                for index, condition in enumerate(ranges.values())
            }
        )
        for index, key in enumerate(ranges):
            counts[key] = totals[f"range_{index}"]
    return counts


def _shown_variant(
    *, variants: list[ProductVariant], variant_id: int | None
) -> ProductVariant | None:
    """Return the variant with variant_id, else the default, else the first."""
    for variant in variants:
        if variant.pk == variant_id:
            return variant
    for variant in variants:
        if variant.is_default:
            return variant
    return variants[0] if variants else None


def _no_products(*, products: QuerySet[Product]) -> QuerySet[Product]:
    """Return an empty queryset that can still be ordered by rank."""
    return products.alias(rank=Value(0.0)).none()
