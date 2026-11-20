from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from django.contrib.postgres.search import SearchVector
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import OuterRef, QuerySet, StringAgg, Subquery, Value
from django.utils import timezone

from catalog.exceptions import (
    AttributeNotAssignedError,
    CategoryCycleError,
    DuplicateVariantError,
    ProductHasNoVariantsError,
    RequiredAttributeMissingError,
    SingleValueAttributeError,
)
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
from catalog.selectors import SEARCH_CONFIG, get_category_path

Scope = ProductTypeAttribute.Scope


def publish_product(*, product: Product) -> Product:
    """Make the product visible and searchable in the store.

    Use from the admin publish action; published_at is stamped on the first
    publish only, so publishing again keeps the product's place under Newest.

    Args:
        product: Product to publish; saved in place.

    Returns:
        The same product instance.

    Raises:
        ProductHasNoVariantsError: when the product has no variants.
    """
    if not product.variants.exists():
        raise ProductHasNoVariantsError()
    product.is_published = True
    product.published_at = product.published_at or timezone.now()
    product.save(update_fields=["is_published", "published_at", "last_updated_at"])
    update_search_vectors(products=Product.objects.filter(pk=product.pk))
    return product


def unpublish_product(*, product: Product) -> Product:
    """Hide the product from the store and make it unavailable to carts.

    Use from the admin unpublish action; published_at is kept.

    Args:
        product: Product to hide; saved in place.

    Returns:
        The same product instance.
    """
    product.is_published = False
    product.save(update_fields=["is_published", "last_updated_at"])
    return product


def set_default_variant(*, variant: ProductVariant) -> ProductVariant:
    """Make the variant its product's single default.

    Use whenever the default changes; the product's other default is demoted in
    the same transaction, as the database allows one default per product.

    Args:
        variant: Variant to promote; saved in place.

    Returns:
        The same variant instance.
    """
    with transaction.atomic():
        ProductVariant.objects.filter(
            product_id=variant.product_id, is_default=True
        ).exclude(pk=variant.pk).update(is_default=False)
        variant.is_default = True
        variant.save(update_fields=["is_default", "last_updated_at"])
    return variant


def check_product_attribute_values(
    *, product_type_id: int, values: Iterable[AttributeValue]
) -> None:
    """Check that values fit the product-scoped attributes of the product type.

    Use before a product's attribute values change, such as in the admin's inline,
    so the problem shows before anything is saved; set_product_attribute_values
    checks the same.

    Args:
        product_type_id: Product type whose assignments apply.
        values: The complete set the product would have.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute gets several values.
        RequiredAttributeMissingError: when a required attribute has no value.
    """
    _check_values(
        product_type_id=product_type_id, scope=Scope.PRODUCT, values=list(values)
    )


def set_product_attribute_values(
    *, product: Product, values: Iterable[AttributeValue]
) -> Product:
    """Replace the product's attribute values with values.

    Use for the product-scoped attributes of the product's type, such as material.

    Args:
        product: Saved product that gets the values.
        values: The complete new set; values left out are removed.

    Returns:
        The same product instance.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute gets several values.
        RequiredAttributeMissingError: when a required attribute has no value.
    """
    values = list(values)
    check_product_attribute_values(
        product_type_id=product.product_type_id, values=values
    )
    product.attribute_values.set(values)
    update_search_vectors(products=Product.objects.filter(pk=product.pk))
    return product


def check_variant_attribute_values(
    *, variant: ProductVariant, values: Iterable[AttributeValue]
) -> None:
    """Check that values fit the variant attributes and no sibling has them.

    Use before a variant's attribute values change, such as in the admin's inline,
    so the problem shows before anything is saved; set_variant_attribute_values
    checks the same.

    Args:
        variant: Variant with its product set; unsaved for a new one.
        values: The complete set the variant would have.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a variant
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute gets several values.
        RequiredAttributeMissingError: when a required or variant-selection
            attribute has no value.
        DuplicateVariantError: when a sibling variant has the same
            variant-selection values.
    """
    values = list(values)
    assignments = _check_values(
        product_type_id=variant.product.product_type_id,
        scope=Scope.VARIANT,
        values=values,
    )
    _check_selection_is_unique(variant=variant, values=values, assignments=assignments)


def set_variant_attribute_values(
    *, variant: ProductVariant, values: Iterable[AttributeValue]
) -> ProductVariant:
    """Replace the variant's attribute values with values.

    Use for the variant-scoped attributes of the product's type, such as size.

    Args:
        variant: Saved variant that gets the values.
        values: The complete new set; values left out are removed.

    Returns:
        The same variant instance.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a variant
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute gets several values.
        RequiredAttributeMissingError: when a required or variant-selection
            attribute has no value.
        DuplicateVariantError: when a sibling variant has the same
            variant-selection values.
    """
    values = list(values)
    check_variant_attribute_values(variant=variant, values=values)
    variant.attribute_values.set(values)
    return variant


def check_category_parent(*, category: Category, parent: Category | None) -> None:
    """Check that parent is neither the category nor one of its subcategories.

    Use before a category's parent changes, such as in the admin's category form,
    so the problem shows before anything is saved; move_category checks the same.

    Args:
        category: Category that would move; a new, unsaved one always may.
        parent: Proposed parent; None, the top level, is always allowed.

    Raises:
        CategoryCycleError: when the move would put the category inside itself.
    """
    if parent is not None and category in get_category_path(category=parent):
        raise CategoryCycleError(category=category)


def move_category(*, category: Category, parent: Category | None) -> Category:
    """Put the category under parent.

    Use whenever a category's parent changes, so the tree can never loop.

    Args:
        category: Category to move; saved in place.
        parent: New parent; None moves the category to the top level.

    Returns:
        The same category instance.

    Raises:
        CategoryCycleError: when parent is the category itself or one of its
            descendants.
    """
    check_category_parent(category=category, parent=parent)
    category.parent = parent
    category.save(update_fields=["parent", "last_updated_at"])
    update_search_vectors(products=Product.objects.filter(is_published=True))
    return category


def update_search_vectors(*, products: QuerySet[Product]) -> int:
    """Rewrite the search_vector of products from the text they are found by.

    Use after a product's name, description, category or attribute values change,
    and for every published product after a category or attribute value is renamed
    or moved; one UPDATE. The name weighs most, then the category with its parent
    and the filterable attribute values, then the description.

    Args:
        products: Plain Product queryset to index.

    Returns:
        The number of products written.
    """
    category = Category.objects.filter(pk=OuterRef("category_id"))
    values = (
        ProductAttributeValue.objects.filter(
            product=OuterRef("pk"), value__attribute__is_filterable=True
        )
        .order_by()
        .values("product")
        .annotate(names=StringAgg("value__name", delimiter=Value(" ")))
        .values("names")
    )
    return products.update(
        search_vector=SearchVector("name", weight="A", config=SEARCH_CONFIG)
        + SearchVector(
            Subquery(category.values("name")),
            Subquery(category.values("parent__name")),
            Subquery(values),
            weight="B",
            config=SEARCH_CONFIG,
        )
        + SearchVector("description", weight="C", config=SEARCH_CONFIG)
    )


def download_product_image(
    *, product: Product, url: str, position: int = 0
) -> ProductImage:
    """Fetch url with a blocking 30 s urlopen and store it as the image at position.

    Use through download_product_image_task from the feed importer; an existing image
    at position is returned without any download.

    Args:
        product: Owner; its name becomes the alt text.
        url: Image URL; the stored file keeps the URL path's basename.
        position: sortable_order of the image.

    Returns:
        The existing or newly saved ProductImage, its file run through imagekit and
        url kept as source_url.

    Raises:
        urllib.error.URLError: including HTTPError, when the fetch fails.
        TimeoutError: when the fetch exceeds 30 seconds.
        ValueError: for an unsupported URL scheme.
        PIL.UnidentifiedImageError: when the content is not an image.
    """
    existing = product.images.filter(sortable_order=position).first()
    if existing is not None:
        return existing
    with urlopen(url, timeout=30) as response:
        content = response.read()
    image = ProductImage(
        product=product, alt=product.name, sortable_order=position, source_url=url
    )
    image.image.save(Path(urlparse(url).path).name, ContentFile(content))
    return image


def _check_values(
    *, product_type_id: int, scope: str, values: list[AttributeValue]
) -> dict[int, ProductTypeAttribute]:
    """Check values against the product type's attribute assignments for scope.

    Returns:
        The scope's ProductTypeAttribute rows keyed by attribute id.

    Raises:
        AttributeNotAssignedError, SingleValueAttributeError or
            RequiredAttributeMissingError.
    """
    assignments = {
        assignment.attribute_id: assignment
        for assignment in ProductTypeAttribute.objects.filter(
            product_type_id=product_type_id, scope=scope
        ).select_related("attribute")
    }
    counts = Counter(value.attribute_id for value in values)
    for value in values:
        assignment = assignments.get(value.attribute_id)
        if assignment is None:
            raise AttributeNotAssignedError(value=value, scope=scope)
        if (
            assignment.attribute.input_type == Attribute.InputType.DROPDOWN
            and counts[value.attribute_id] > 1
        ):
            raise SingleValueAttributeError(attribute=assignment.attribute)
    missing = [
        assignment.attribute.name
        for assignment in assignments.values()
        if (assignment.is_required or assignment.is_variant_selection)
        and assignment.attribute_id not in counts
    ]
    if missing:
        raise RequiredAttributeMissingError(attributes=", ".join(missing))
    return assignments


def _check_selection_is_unique(
    *,
    variant: ProductVariant,
    values: list[AttributeValue],
    assignments: dict[int, ProductTypeAttribute],
) -> None:
    """Raise DuplicateVariantError when a sibling has the same selection values."""
    selection_ids = {
        attribute_id
        for attribute_id, assignment in assignments.items()
        if assignment.is_variant_selection
    }
    if not selection_ids:
        return
    selection = {value.pk for value in values if value.attribute_id in selection_ids}
    siblings = defaultdict(set)
    rows = (
        VariantAttributeValue.objects.filter(
            variant__product_id=variant.product_id,
            value__attribute_id__in=selection_ids,
        )
        .exclude(variant_id=variant.pk)
        .values_list("variant_id", "value_id")
    )
    for variant_id, value_id in rows:
        siblings[variant_id].add(value_id)
    if selection in siblings.values():
        raise DuplicateVariantError()
