from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from catalog.models import (
    Attribute,
    AttributeValue,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductTypeAttribute,
    ProductVariant,
    VariantAttributeValue,
)

Scope = ProductTypeAttribute.Scope


def set_product_attribute_values(
    *, product: Product, values: Iterable[AttributeValue]
) -> Product:
    """Replace the product's attribute values, validating them against its type.

    Use from admin forms or data loading once the product is saved; not atomic on
    its own, so wrap it with the caller's other writes.

    Args:
        product: Owner of the through rows.
        values: Values whose attributes are PRODUCT-scoped on the product type.

    Returns:
        The same product instance.

    Raises:
        ValidationError: attribute_not_assigned when a value's attribute is not a
            PRODUCT attribute of the product type.
        ValidationError: single_value when a dropdown attribute gets several values.
        ValidationError: attribute_required when a required attribute has no value.
    """
    values = list(values)
    _validate_values(
        product_type_id=product.product_type_id, scope=Scope.PRODUCT, values=values
    )
    _replace_values(
        ProductAttributeValue, owner_field="product", owner=product, values=values
    )
    return product


def set_variant_attribute_values(
    *, variant: ProductVariant, values: Iterable[AttributeValue]
) -> ProductVariant:
    """Replace the variant's attribute values, validating them against its type.

    Use from create_variant or admin forms on a saved variant; not atomic on its
    own, so wrap it with the caller's other writes.

    Args:
        variant: Owner of the through rows.
        values: Values whose attributes are VARIANT-scoped on the product type.

    Returns:
        The same variant instance.

    Raises:
        ValidationError: attribute_not_assigned when a value's attribute is not a
            VARIANT attribute of the product type.
        ValidationError: single_value when a dropdown attribute gets several values.
        ValidationError: attribute_required when a required attribute has no value.
        ValidationError: selection_incomplete when a variant-selection attribute has
            no value.
        ValidationError: duplicate_variant when a sibling has the same selection.
    """
    values = list(values)
    assignments = _validate_values(
        product_type_id=variant.product.product_type_id,
        scope=Scope.VARIANT,
        values=values,
    )
    _validate_variant_selection(variant=variant, values=values, assignments=assignments)
    _replace_values(
        VariantAttributeValue, owner_field="variant", owner=variant, values=values
    )
    return variant


def create_variant(
    *,
    product: Product,
    sku: str,
    price: Decimal,
    attribute_values: Iterable[AttributeValue] = (),
    **fields: Any,
) -> ProductVariant:
    """Create a variant atomically with full_clean; the product's first one is default.

    Use from admin or seeding code; the feed importer bulk-creates variants instead.

    Args:
        product: Parent product.
        sku: Unique sku.
        price: Selling price.
        attribute_values: Applied through set_variant_attribute_values after saving.
        **fields: Any other ProductVariant field.

    Returns:
        The saved variant with its attribute values applied.

    Raises:
        ValidationError: unique, under sku, when the sku already exists.
        ValidationError: None as the code, under __all__, when a model check
            constraint is violated; other full_clean field codes pass through.
        ValidationError: any set_variant_attribute_values code.
        TypeError: when **fields names an unknown model field.
    """
    with transaction.atomic():
        variant = ProductVariant(
            product=product,
            sku=sku,
            price=price,
            is_default=not product.variants.exists(),
            **fields,
        )
        variant.full_clean()
        variant.save()
        set_variant_attribute_values(variant=variant, values=attribute_values)
    return variant


def set_default_variant(*, variant: ProductVariant) -> ProductVariant:
    """Make the variant its product's single default inside a transaction.

    Use from admin or seeding code; siblings are demoted with update(), so their
    last_updated_at stays untouched.

    Returns:
        The same variant instance, saved.
    """
    with transaction.atomic():
        ProductVariant.objects.filter(
            product_id=variant.product_id, is_default=True
        ).exclude(pk=variant.pk).update(is_default=False)
        variant.is_default = True
        variant.save(update_fields=["is_default", "last_updated_at"])
    return variant


def publish_product(*, product: Product, at: datetime | None = None) -> Product:
    """Publish the product now or at a future time; it must have a variant.

    Use from the admin publish action; an existing published_at is kept when at is
    omitted, so re-publishing does not reset the date.

    Args:
        product: Product to publish; saved in place.
        at: Publication time; a future value hides the product until then.

    Returns:
        The same product instance.

    Raises:
        ValidationError: no_variants when the product has no variants.
    """
    if not product.variants.exists():
        raise ValidationError(
            "A product needs at least one variant before it can be published.",
            code="no_variants",
        )
    product.is_published = True
    product.published_at = at or product.published_at or timezone.now()
    product.save(update_fields=["is_published", "published_at", "last_updated_at"])
    return product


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


def _validate_values(
    *, product_type_id: int, scope: str, values: list[AttributeValue]
) -> dict[int, ProductTypeAttribute]:
    """Check values against the product type's attribute assignments for scope.

    Returns:
        The scope's ProductTypeAttribute rows keyed by attribute id.

    Raises:
        ValidationError: attribute_not_assigned, single_value or attribute_required.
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
            raise ValidationError(
                "%(value)s is not a %(scope)s attribute value of this product type.",
                code="attribute_not_assigned",
                params={"value": value, "scope": scope},
            )
        if (
            assignment.attribute.input_type == Attribute.InputType.DROPDOWN
            and counts[value.attribute_id] > 1
        ):
            raise ValidationError(
                "%(attribute)s accepts a single value.",
                code="single_value",
                params={"attribute": assignment.attribute},
            )
    missing = [
        assignment.attribute
        for assignment in assignments.values()
        if assignment.is_required and assignment.attribute_id not in counts
    ]
    if missing:
        raise ValidationError(
            "Required attributes are missing: %(attributes)s.",
            code="attribute_required",
            params={"attributes": ", ".join(str(attribute) for attribute in missing)},
        )
    return assignments


def _validate_variant_selection(
    *,
    variant: ProductVariant,
    values: list[AttributeValue],
    assignments: dict[int, ProductTypeAttribute],
) -> None:
    """Require a value for every variant-selection attribute and a unique combination.

    Raises:
        ValidationError: selection_incomplete or duplicate_variant.
    """
    selection_ids = {
        attribute_id
        for attribute_id, assignment in assignments.items()
        if assignment.is_variant_selection
    }
    if not selection_ids:
        return
    selected = {
        value.attribute_id for value in values if value.attribute_id in selection_ids
    }
    if selected != selection_ids:
        raise ValidationError(
            "Every variant selection attribute needs a value.",
            code="selection_incomplete",
        )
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
        raise ValidationError(
            "Another variant of this product already has this combination.",
            code="duplicate_variant",
        )


def _replace_values[M: (ProductAttributeValue, VariantAttributeValue)](
    model: type[M],
    *,
    owner_field: str,
    owner: Product | ProductVariant,
    values: list[AttributeValue],
) -> None:
    """Delete the owner's through rows not in values and insert the missing ones."""
    model.objects.filter(**{owner_field: owner}).exclude(
        value_id__in=[value.pk for value in values]
    ).delete()
    model.objects.bulk_create(
        [model(value=value, **{owner_field: owner}) for value in values],
        ignore_conflicts=True,
    )
