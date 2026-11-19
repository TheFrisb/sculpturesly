from collections import defaultdict
from dataclasses import dataclass

from django.db.models import Min, Q, QuerySet

from catalog.models import Category, Product, ProductImage, ProductVariant

SORTS = {
    "newest": ("-published_at", "-pk"),
    "price": ("min_price", "pk"),
    "-price": ("-min_price", "-pk"),
}


@dataclass(frozen=True, slots=True)
class ProductDetail:
    """What a product page shows: every variant, the one shown and its images.

    variant is None only when the product has no variants left.
    """

    product: Product
    variants: list[ProductVariant]
    variant: ProductVariant | None
    images: list[ProductImage]


def list_products(
    *, category: Category | None = None, sort: str = "newest"
) -> QuerySet[Product]:
    """Return the published products for product cards as an unevaluated queryset.

    Use for every storefront grid; paginate, slice or filter the result further.

    Args:
        category: Limit to this category and its active subcategories.
        sort: A key of SORTS.

    Returns:
        Products annotated with min_price, their lowest variant price, with images
        prefetched.

    Raises:
        KeyError: when sort is not a key of SORTS.
    """
    products = Product.objects.filter(is_published=True)
    if category is not None:
        products = products.filter(
            category_id__in=_category_branch_ids(category=category)
        )
    return (
        products.annotate(min_price=Min("variants__price"))
        .prefetch_related("images")
        .order_by(*SORTS[sort])
    )


def get_product_detail(
    *, product: Product, variant_id: int | None = None
) -> ProductDetail:
    """Collect a product's variants, the one to show and that variant's images.

    Use in the product view once the published product is loaded; two queries.

    Args:
        product: Product to show.
        variant_id: Variant the visitor picked; None or an id of another product
            falls back to the default variant, then to the first one.

    Returns:
        A ProductDetail whose variants have product and product type loaded, as
        get_available_quantities needs; images are those tied to the shown variant
        or to no variant at all.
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
    return ProductDetail(
        product=product, variants=variants, variant=variant, images=images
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
