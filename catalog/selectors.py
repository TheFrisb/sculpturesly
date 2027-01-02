import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from django.db.models import (
    CharField,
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
from django.db.models.functions import MD5, Cast, Greatest, Length, Lower
from django.utils.text import capfirst

from catalog.models import (
    Attribute,
    AttributeValue,
    Category,
    Collection,
    CollectionLine,
    CollectionLineValue,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductTypeAttribute,
    ProductVariant,
    VariantAttributeValue,
)

DEFAULT_SORT = "featured"
FEATURED = ("tier", MD5(Cast("pk", CharField())), "pk")
SORTS = {
    DEFAULT_SORT: FEATURED,
    "newest": ("-published_at", "-pk"),
    "price": (F("min_price").asc(nulls_last=True), "pk"),
    "-price": (F("min_price").desc(nulls_last=True), "-pk"),
}
MATERIAL_SLUG = "material"
COLOUR_SLUG = "colour"
KIND_SLUG = "kind"
SKU_PARTS = 3
MULTICOLOURED_SLUG = "multicoloured"
MOST_NAMES = 3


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
        """Return the photos for shares and search engines, by get_gallery."""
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
            category_id__in=get_category_branch_ids(category_ids=[category.pk])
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


def get_colour_names(*, values: Sequence[AttributeValue]) -> list[str]:
    """Return colour values as single colours, such as Brown, Bronze and Green.

    A value that names several colours is taken apart; when that makes more than
    MOST_NAMES, each value gives its first one. Multicoloured names no colour and is
    left out.
    """
    groups = [
        [capfirst(name) for name in re.split(r",\s*|\s*&\s*", value.name) if name]
        for value in values
        if value.slug != MULTICOLOURED_SLUG
    ]
    names = [name for group in groups for name in group]
    if len(names) > MOST_NAMES:
        return [group[0] for group in groups][:MOST_NAMES]
    return names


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


def get_distinct_title(*, title: str, name: str, detail: ProductDetail) -> str:
    """Return title with what tells the piece from the others that share it.

    "Standing Bull · Bronze sculpture" becomes "…, 22 cm" beside one of another height.
    The others are the published products with the same name and material, sold out or
    not, so that a title does not change with the stock.

    Args:
        title: The answer of get_product_title.
        name: The product's name without its article.
    """
    if detail.variant is None:
        return title
    others = (
        ProductVariant.objects.filter(
            Q(product__name__iexact=name)
            | Q(product__name__iexact=f"a {name}")
            | Q(product__name__iexact=f"an {name}"),
            is_default=True,
            product__is_published=True,
        )
        .exclude(product=detail.product)
        .select_related("product")
        .prefetch_related(
            Prefetch(
                "product__attribute_values",
                queryset=AttributeValue.objects.filter(
                    attribute__slug__in=(MATERIAL_SLUG, COLOUR_SLUG)
                ).select_related("attribute"),
                to_attr="title_values",
            )
        )
    )
    short_title = get_product_title(name=name, materials=detail.materials, path=[])
    rivals = []
    for other in others:
        values = defaultdict(list)
        for value in getattr(other.product, "title_values", []):
            values[value.attribute.slug].append(value)
        if short_title == get_product_title(
            name=name, materials=values[MATERIAL_SLUG], path=[]
        ):
            rivals.append(list_title_parts(variant=other, colours=values[COLOUR_SLUG]))
    colours = [
        value
        for row in detail.attributes
        if row.attribute.slug == COLOUR_SLUG
        for value in row.values
    ]
    own = list_title_parts(variant=detail.variant, colours=colours)
    return ", ".join([title, *pick_telling_parts(own=own, others=rivals)])


def list_title_parts(
    *, variant: ProductVariant, colours: Sequence[AttributeValue]
) -> tuple[str, str, str]:
    """Return a variant's height, width and colours as a title says them.

    Such as "68 cm", "40 cm wide" and "black, blue"; what is not on file is empty.
    """
    height, width = variant.height_mm, variant.width_mm
    return (
        f"{round(height / 10)} cm" if height else "",
        f"{round(width / 10)} cm wide" if width else "",
        ", ".join(get_exact_names(values=colours)).lower(),
    )


def pick_telling_parts(
    *, own: Sequence[str], others: Iterable[Sequence[str]]
) -> list[str]:
    """Return the first parts of own that tell it from others, as few as it takes.

    Args:
        own: The answer of list_title_parts for a piece.
        others: Those of the pieces that share its title.
    """
    alike = list(others)
    picked = []
    for place, part in enumerate(own):
        if any(other[place] != part for other in alike):
            alike = [other for other in alike if other[place] == part]
            if part:
                picked.append(part)
    return picked


def get_category_path(
    *, category: Category, categories: Mapping[int, Category] | None = None
) -> list[Category]:
    """Return the category's ancestors from the root down, ending with itself.

    Args:
        categories: Every category by its id, for a caller that asks for many paths;
            None to read the ones above category here.
    """
    if category.parent_id is None:
        return [category]
    if categories is None:
        parents = dict(Category.objects.order_by().values_list("pk", "parent_id"))
    else:
        parents = {pk: row.parent_id for pk, row in categories.items()}
    over: list[int] = []
    parent_id = category.parent_id
    while parent_id is not None and parent_id not in (category.pk, *over):
        over.append(parent_id)
        parent_id = parents.get(parent_id)
    rows = Category.objects.in_bulk(over) if categories is None else categories
    return [*(rows[pk] for pk in reversed(over) if pk in rows), category]


def get_value_collection_ids(*, value_ids: Iterable[int]) -> dict[int, int]:
    """Return the id of the page of each attribute value that has one, by its own id.

    That is the published collection, in the group of the value's filter, with a line
    that names the value and nothing else than values of that filter: Dogs for dogs,
    Brass & copper for brass.
    """
    lines = (
        CollectionLine.objects.filter(
            values__in=list(value_ids),
            collection__is_published=True,
            collection__group__attribute__isnull=False,
            categories=None,
            price_from=None,
            price_below=None,
            size_from_cm=None,
            size_below_cm=None,
            is_in_stock=False,
            is_parcel=False,
        )
        .order_by()
        .values_list("pk", "collection_id", "collection__group__attribute_id")
        .distinct()
    )
    found = {pk: (collection_id, attribute) for pk, collection_id, attribute in lines}
    named = defaultdict(dict)
    for line_id, value_id, attribute_id in CollectionLineValue.objects.filter(
        line__in=found
    ).values_list("line_id", "value_id", "value__attribute_id"):
        named[line_id][value_id] = attribute_id
    return {
        value_id: collection_id
        for line_id, (collection_id, attribute) in sorted(found.items(), reverse=True)
        for value_id in named[line_id]
        if set(named[line_id].values()) == {attribute}
    }


def get_value_collections(*, values: Iterable[AttributeValue]) -> dict[int, Collection]:
    """Return the page of each attribute value that has one, by the value's id.

    They are those of get_value_collection_ids, with the cover and the page that each
    opens.
    """
    ids = get_value_collection_ids(value_ids=[value.pk for value in values])
    pages = Collection.objects.select_related(
        "cover", "opens_category", "opens_collection"
    ).in_bulk(set(ids.values()))
    return {value_id: pages[page_id] for value_id, page_id in ids.items()}


def get_active_category_path(
    *, category: Category, categories: Mapping[int, Category] | None = None
) -> list[Category]:
    """Return get_category_path without the inactive categories.

    Args:
        categories: As for get_category_path.
    """
    return [
        row
        for row in get_category_path(category=category, categories=categories)
        if row.is_active
    ]


def read_category_children(*, only_active: bool = True) -> dict[int | None, list[int]]:
    """Return the ids of the categories right under each one, by its id.

    Args:
        only_active: Leave out the inactive ones.
    """
    rows = Category.objects.values_list("pk", "parent_id")
    if only_active:
        rows = rows.filter(is_active=True)
    children = defaultdict(list)
    for pk, parent_id in rows:
        children[parent_id].append(pk)
    return dict(children)


def get_category_branch_ids(
    *,
    category_ids: Iterable[int],
    only_active: bool = True,
    children: Mapping[int | None, Sequence[int]] | None = None,
) -> list[int]:
    """Return the ids of categories and their descendants.

    Args:
        only_active: Leave out inactive descendants and everything below them.
        children: What read_category_children returned, to read it once for many
            branches.
    """
    if children is None:
        children = read_category_children(only_active=only_active)
    found = set()
    pending = list(category_ids)
    while pending:
        pk = pending.pop()
        if pk not in found:
            found.add(pk)
            pending.extend(children.get(pk, ()))
    return sorted(found)


def find_product_by_sku_ending(*, slug: str) -> Product | None:
    """Return the product whose SKU ends an address such as lady-justice-tbe-88.

    Punctuation and capitals do not count, so bb-3233 finds BB-32/33. The longest SKU
    wins. The product may be unpublished.
    """
    parts = slug.lower().split("-")
    endings = ["".join(parts[-size:]) for size in range(1, SKU_PARTS + 1)]
    plain = Func(
        Lower("sku"),
        Value("[^a-z0-9]"),
        Value(""),
        Value("g"),
        function="regexp_replace",
        output_field=TextField(),
    )
    variant = (
        ProductVariant.objects.annotate(plain_sku=plain)
        .filter(plain_sku__in=endings)
        .select_related("product")
        .order_by(Length("plain_sku").desc())
        .first()
    )
    return variant.product if variant is not None else None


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
