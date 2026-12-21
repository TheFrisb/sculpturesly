import logging
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from django.contrib.postgres.search import SearchVector
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import (
    F,
    Func,
    OuterRef,
    Q,
    QuerySet,
    StringAgg,
    Subquery,
    TextField,
    Value,
)
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.text import slugify
from PIL import Image

from catalog.exceptions import (
    AttributeNotAssignedError,
    CategoryCycleError,
    DuplicateVariantError,
    ProductHasNoCategoryError,
    ProductHasNoDescriptionError,
    ProductHasNoPhotoError,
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
    SlugRedirect,
    VariantAttributeValue,
)
from catalog.selectors import get_category_path
from common.images import generate_renditions
from common.search import SEARCH_CONFIG

logger = logging.getLogger(__name__)

IMAGE_URL_SCHEMES = ("http", "https")
IMAGE_MAX_BYTES = 50 * 1024 * 1024
EMPTY_NAME_SLUG = "product"

Scope = ProductTypeAttribute.Scope


@dataclass(frozen=True, slots=True)
class ProductCopy:
    """Written copy for a product and one of its photos.

    values holds existing attribute values. facts holds free text per attribute,
    stored as a value of that attribute when the copy is applied.
    """

    name: str
    description: str
    long_description: str
    alt: str
    category: Category | None
    values: list[AttributeValue]
    facts: dict[Attribute, str]


def publish_product(*, product: Product) -> Product:
    """Publish the product and index it for search.

    published_at keeps the first publication date.

    Raises:
        ProductHasNoVariantsError: when the product has no variants.
        ProductHasNoDescriptionError: when its short description is blank.
        ProductHasNoCategoryError: when it has no category.
        ProductHasNoPhotoError: when it has no photo.
    """
    if not product.variants.exists():
        raise ProductHasNoVariantsError()
    if not product.description.strip():
        raise ProductHasNoDescriptionError()
    if product.category_id is None:
        raise ProductHasNoCategoryError()
    if not product.images.exists():
        raise ProductHasNoPhotoError()
    product.is_published = True
    product.published_at = product.published_at or timezone.now()
    with transaction.atomic():
        product.save(update_fields=["is_published", "published_at", "last_updated_at"])
        update_search_vectors(products=Product.objects.filter(pk=product.pk))
    logger.info("Product %s published", product.pk)
    return product


def unpublish_product(*, product: Product) -> Product:
    """Hide the product from the store and make it unavailable to carts."""
    product.is_published = False
    product.save(update_fields=["is_published", "last_updated_at"])
    logger.info("Product %s unpublished", product.pk)
    return product


def set_products_adult(*, products: QuerySet[Product], is_adult: bool) -> int:
    """Mark the products as adult, or clear the mark.

    An adult product is left out of listings, search, the sitemap and the Meta and
    TikTok feeds; its page still opens by link.

    Returns:
        The number of products whose mark changed.
    """
    count = products.exclude(is_adult=is_adult).update(
        is_adult=is_adult, last_updated_at=timezone.now()
    )
    logger.info("%s products set to is_adult=%s", count, is_adult)
    return count


def set_products_tier(*, products: QuerySet[Product], tier: Product.Tier) -> int:
    """Move the products to a tier of the Featured order.

    Returns:
        The number of products whose tier changed.
    """
    count = products.exclude(tier=tier).update(
        tier=tier, last_updated_at=timezone.now()
    )
    logger.info("%s products moved to tier %s", count, tier.value)
    return count


def delete_attribute_values(*, values: QuerySet[AttributeValue]) -> int:
    """Take the values off every product and variant that has them, and delete them.

    A value in use cannot be deleted any other way. The search vectors of the
    products that had one are refreshed. Nothing checks that a required attribute
    keeps a value.

    Returns:
        The number of values deleted.
    """
    ids = list(values.values_list("pk", flat=True))
    chosen = ProductAttributeValue.objects.filter(value_id__in=ids)
    product_ids = list(chosen.values_list("product_id", flat=True).distinct())
    with transaction.atomic():
        chosen.delete()
        VariantAttributeValue.objects.filter(value_id__in=ids).delete()
        AttributeValue.objects.filter(pk__in=ids).delete()
        update_search_vectors(products=Product.objects.filter(pk__in=product_ids))
    logger.info(
        "%s attribute values deleted, taken off %s products",
        len(ids),
        len(product_ids),
    )
    return len(ids)


def add_attribute_value(*, products: QuerySet[Product], value: AttributeValue) -> int:
    """Give a value to every product among products that may take it.

    A product takes it when its product type has the value's attribute as a
    product attribute and, for a dropdown attribute, when it has no value of that
    attribute yet. The search vectors of the products that took it are refreshed.

    Returns:
        The number of products that gained the value.
    """
    assigned = ProductTypeAttribute.objects.filter(
        attribute_id=value.attribute_id, scope=Scope.PRODUCT
    )
    products = products.filter(
        product_type_id__in=assigned.values("product_type_id")
    ).exclude(attribute_values=value)
    if value.attribute.input_type == Attribute.InputType.DROPDOWN:
        products = products.exclude(attribute_values__attribute=value.attribute_id)
    ids = list(products.values_list("pk", flat=True))
    with transaction.atomic():
        ProductAttributeValue.objects.bulk_create(
            ProductAttributeValue(product_id=pk, value=value) for pk in ids
        )
        chosen = Product.objects.filter(pk__in=ids)
        chosen.update(last_updated_at=timezone.now())
        update_search_vectors(products=chosen)
    logger.info("Attribute value %s added to %s products", value.pk, len(ids))
    return len(ids)


def remember_product_slug(*, product: Product, old_slug: str) -> None:
    """Redirect the product's previous slug to the product.

    Args:
        product: Product with its new slug saved.
        old_slug: Previous slug; ignored when empty or unchanged.
    """
    _remember_slug(target={"product": product}, old_slug=old_slug, slug=product.slug)


def remember_category_slug(*, category: Category, old_slug: str) -> None:
    """Redirect the category's previous slug to the category.

    Args:
        category: Category with its new slug saved.
        old_slug: Previous slug; ignored when empty or unchanged.
    """
    _remember_slug(target={"category": category}, old_slug=old_slug, slug=category.slug)


def set_default_variant(*, variant: ProductVariant) -> ProductVariant:
    """Make the variant its product's only default."""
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
    """Check values against the product-scoped attributes of the product type.

    Args:
        product_type_id: Product type whose assignments apply.
        values: The complete set for the product.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute has several values.
        RequiredAttributeMissingError: when a required attribute has no value.
    """
    _check_values(
        product_type_id=product_type_id, scope=Scope.PRODUCT, values=list(values)
    )


def set_product_attribute_values(
    *, product: Product, values: Iterable[AttributeValue]
) -> Product:
    """Replace the product's attribute values and refresh its search vector.

    Args:
        product: Saved product.
        values: The complete new set; values left out are removed.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute has several values.
        RequiredAttributeMissingError: when a required attribute has no value.
    """
    values = list(values)
    check_product_attribute_values(
        product_type_id=product.product_type_id, values=values
    )
    product.attribute_values.set(values)
    update_search_vectors(products=Product.objects.filter(pk=product.pk))
    return product


def file_product(
    *,
    product: Product,
    category: Category | None,
    values: Iterable[AttributeValue],
    attributes: Iterable[Attribute],
) -> Product:
    """File a product again: move it and replace its values of some attributes.

    Args:
        product: Saved product.
        category: Category to move it to; None keeps the one it has.
        values: The complete new set for attributes.
        attributes: Attributes whose values are replaced; the product's values of
            every other attribute stay.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute has several values.
        RequiredAttributeMissingError: when a required attribute has no value.
    """
    kept = product.attribute_values.exclude(attribute__in=list(attributes))
    with transaction.atomic():
        if category is not None:
            product.category = category
        product.save(update_fields=["category", "last_updated_at"])
        set_product_attribute_values(product=product, values=[*kept, *values])
    return product


def check_variant_attribute_values(
    *, variant: ProductVariant, values: Iterable[AttributeValue]
) -> None:
    """Check values against the variant attributes and the sibling variants.

    Args:
        variant: Variant with its product set; may be unsaved.
        values: The complete set for the variant.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a variant
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute has several values.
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
    """Replace the variant's attribute values.

    Args:
        variant: Saved variant.
        values: The complete new set; values left out are removed.

    Raises:
        AttributeNotAssignedError: when a value's attribute is not a variant
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute has several values.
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
    """Check that parent is neither the category nor one of its descendants.

    Args:
        category: Category to move; may be unsaved.
        parent: Proposed parent; None is the top level.

    Raises:
        CategoryCycleError: when the move would create a cycle.
    """
    if parent is not None and category in get_category_path(category=parent):
        raise CategoryCycleError(category=category)


def move_category(*, category: Category, parent: Category | None) -> Category:
    """Move the category under parent and refresh the affected search vectors.

    Args:
        category: Category to move; saved in place.
        parent: New parent; None is the top level.

    Raises:
        CategoryCycleError: when parent is the category itself or one of its
            descendants.
    """
    check_category_parent(category=category, parent=parent)
    category.parent = parent
    with transaction.atomic():
        category.save(update_fields=["parent", "last_updated_at"])
        update_search_vectors_of(category=category)
    return category


def update_search_vectors_of(
    *,
    category: Category | None = None,
    attribute: Attribute | None = None,
    value: AttributeValue | None = None,
) -> int:
    """Refresh the search vectors of the published products indexed under a row's name.

    Call after the name is saved. Arguments combine with AND; without any, every
    published product is refreshed.

    Args:
        category: Selects its products and those of its direct subcategories, which
            are also indexed under the parent's name.
        attribute: Selects the products with any value of it.
        value: Selects the products with this value.

    Returns:
        The number of products updated.
    """
    products = Product.objects.filter(is_published=True)
    if category is not None:
        products = products.filter(Q(category=category) | Q(category__parent=category))
    chosen = ProductAttributeValue.objects.all()
    if attribute is not None:
        chosen = chosen.filter(value__attribute=attribute)
    if value is not None:
        chosen = chosen.filter(value=value)
    if attribute is not None or value is not None:
        products = products.filter(pk__in=chosen.values("product"))
    return update_search_vectors(products=products)


def update_search_vectors(*, products: QuerySet[Product]) -> int:
    """Rebuild search_vector and search_words for products.

    Weights: A for the name, B for the category, its parent and the filterable
    attribute values, C for the description. search_words holds the vector's lexemes
    as space-separated text.

    Args:
        products: Plain Product queryset, without annotations.

    Returns:
        The number of products updated.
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
    count = products.update(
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
    products.update(
        search_words=Coalesce(
            Func(
                Func(F("search_vector"), function="tsvector_to_array"),
                Value(" "),
                function="array_to_string",
                output_field=TextField(),
            ),
            Value(""),
        )
    )
    return count


def download_product_image(
    *, product: Product, url: str, position: int = 0
) -> ProductImage:
    """Download url and store it as the product's image at position.

    Returns the existing image without a download when position is taken. The check is
    repeated under a row lock on the product, so concurrent runs store one image.

    Args:
        product: Owner; its name becomes the alt text.
        url: Image URL, kept as source_url.
        position: sortable_order of the image.

    Raises:
        urllib.error.URLError: including HTTPError, when the request fails.
        TimeoutError: when the server stalls for 30 seconds.
        ValueError: when the URL is not http or https, or the file exceeds
            IMAGE_MAX_BYTES.
        PIL.UnidentifiedImageError: when the content is not an image.
    """
    existing = product.images.filter(sortable_order=position).first()
    if existing is not None:
        return existing
    if urlparse(url).scheme not in IMAGE_URL_SCHEMES:
        raise ValueError(f"Unsupported image URL scheme: {url}")
    with urlopen(url, timeout=30) as response:
        content = response.read(IMAGE_MAX_BYTES + 1)
    if len(content) > IMAGE_MAX_BYTES:
        raise ValueError(f"Image is larger than {IMAGE_MAX_BYTES} bytes: {url}")
    with transaction.atomic():
        Product.objects.select_for_update().get(pk=product.pk)
        existing = product.images.filter(sortable_order=position).first()
        if existing is not None:
            return existing
        image = ProductImage(
            product=product, alt=product.name, sortable_order=position, source_url=url
        )
        image.image.save(Path(urlparse(url).path).name, ContentFile(content))
    return image


def replace_product_image(
    *, image: ProductImage, photo: Image.Image, upscaler: str
) -> ProductImage:
    """Replace a product photo with an enlarged copy, keeping the first as original.

    The replaced file and its renditions stay in storage, so existing URLs keep
    working. If generating a rendition fails, the database row is left unchanged.

    Args:
        image: Product photo to replace; saved in place.
        photo: Enlarged photo; stored as JPEG and shrunk to the image field's size
            limit.
        upscaler: Name of the upscaler, stored on the image.
    """
    content = BytesIO()
    photo.convert("RGB").save(content, "JPEG", quality=100, subsampling=0)
    if not image.original:
        image.original = image.image.name
    image.upscaler = upscaler
    image.image.save("upscaled.jpg", ContentFile(content.getvalue()), save=False)
    with transaction.atomic():
        image.save(update_fields=["image", "original", "upscaler", "last_updated_at"])
    return image


def generate_product_image_renditions(*, image: ProductImage) -> ProductImage:
    """Generate the renditions of a product photo that are missing from storage.

    Raises:
        OSError: when the stored file is missing or is not an image.
    """
    generate_renditions(instance=image)
    return image


def get_free_product_slugs(*, names: list[str]) -> list[str]:
    """Return an unused product slug per name, numbered when the plain slug is taken.

    Args:
        names: Product names; equal names get different slugs.

    Returns:
        The slugs, in the order of names.
    """
    if not names:
        return []
    bases = [_name_slug(name=name) for name in names]
    starts = Q()
    for base in set(bases):
        starts |= Q(slug__startswith=base)
    taken = set(Product.objects.filter(starts).values_list("slug", flat=True))
    slugs = []
    for base in bases:
        slug, number = base, 1
        while slug in taken:
            number += 1
            slug = f"{base}-{number}"
        taken.add(slug)
        slugs.append(slug)
    return slugs


def replace_product_copy(
    *,
    product: Product,
    image: ProductImage | None,
    copy: ProductCopy,
    writer: str,
    force: bool = False,
) -> Product:
    """Apply written copy to a product without overwriting manual edits.

    The name and slug change only on a never-published product, and only with force or
    while its slug still derives from its name and writer is empty. The supplier's name
    is kept as original_name. Descriptions, category and attributes are filled only
    where empty, and the alt text is replaced only while empty or a name of the product;
    force replaces all of these. A copy without a category keeps the current one.

    Args:
        product: Product to update; reloaded and row-locked inside the call.
        image: Photo of the product that copy.alt describes; None leaves every alt
            text unchanged.
        copy: Copy to apply.
        writer: Name of the copy's author, stored on the product.
        force: Replace fields that already have a value.

    Returns:
        The reloaded product, as saved.

    Raises:
        Product.DoesNotExist: when the product no longer exists.
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute has several values.
        RequiredAttributeMissingError: when a required attribute has no value.
        IntegrityError: when another product has the new slug.
    """
    with transaction.atomic():
        product = Product.objects.select_for_update().get(pk=product.pk)
        is_as_named = _is_slug_of_name(slug=product.slug, name=product.name)
        if not product.original_name:
            if is_as_named:
                product.original_name = product.name
            elif image is not None and _is_slug_of_name(
                slug=product.slug, name=image.alt
            ):
                product.original_name = image.alt
        names = {"", product.name, product.original_name}
        fields = ["original_name", "writer", "last_updated_at"]
        if product.published_at is None and (
            force or (is_as_named and not product.writer)
        ):
            product.name = copy.name
            fields.append("name")
            if not _is_slug_of_name(slug=product.slug, name=copy.name):
                product.slug = get_free_product_slugs(names=[copy.name])[0]
                fields.append("slug")
        if force or not product.description:
            product.description = copy.description
            fields.append("description")
        if force or not product.long_description:
            product.long_description = copy.long_description
            fields.append("long_description")
        if copy.category is not None and (force or product.category_id is None):
            product.category = copy.category
            fields.append("category")
        product.writer = writer
        product.save(update_fields=fields)
        written = [*copy.values, *_fact_values(facts=copy.facts)]
        replaced = {value.attribute_id for value in written} if force else set()
        values = [
            value
            for value in product.attribute_values.all()
            if value.attribute_id not in replaced
        ]
        kept = {value.attribute_id for value in values}
        values += [value for value in written if value.attribute_id not in kept]
        set_product_attribute_values(product=product, values=values)
        if image is not None and (force or image.alt in names):
            ProductImage.objects.filter(pk=image.pk, product=product).update(
                alt=copy.alt, last_updated_at=timezone.now()
            )
    return product


def _remember_slug(
    *, target: dict[str, Product | Category], old_slug: str, slug: str
) -> None:
    """Redirect old_slug to target and delete any redirect from slug."""
    if not old_slug or old_slug == slug:
        return
    ((field, row),) = target.items()
    kind = {f"{field}__isnull": False}
    with transaction.atomic():
        SlugRedirect.objects.filter(old_slug=slug, **kind).delete()
        SlugRedirect.objects.update_or_create(
            old_slug=old_slug, **kind, defaults=target
        )
    logger.info("Slug of %s %s changed, old one redirected", field, row.pk)


def _name_slug(*, name: str) -> str:
    """Return the unnumbered slug of a product name."""
    return slugify(name) or EMPTY_NAME_SLUG


def _is_slug_of_name(*, slug: str, name: str) -> bool:
    """Return whether slug derives from name, numbered or not."""
    base = _name_slug(name=name)
    return slug == base or (
        slug.startswith(f"{base}-") and slug[len(base) + 1 :].isdecimal()
    )


def _fact_values(*, facts: dict[Attribute, str]) -> list[AttributeValue]:
    """Return one attribute value per fact, matched by slug or created."""
    values = []
    for attribute, text in facts.items():
        value, _ = AttributeValue.objects.get_or_create(
            attribute=attribute, slug=slugify(text), defaults={"name": text}
        )
        values.append(value)
    return values


def _check_values(
    *, product_type_id: int, scope: str, values: list[AttributeValue]
) -> dict[int, ProductTypeAttribute]:
    """Check values against the scope's assignments and return them by attribute id."""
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
