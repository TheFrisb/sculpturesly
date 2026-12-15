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
from imagekit.models import ImageSpecField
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
from common.search import SEARCH_CONFIG

logger = logging.getLogger(__name__)

IMAGE_URL_SCHEMES = ("http", "https")
IMAGE_MAX_BYTES = 50 * 1024 * 1024
EMPTY_NAME_SLUG = "product"

Scope = ProductTypeAttribute.Scope


@dataclass(frozen=True, slots=True)
class ProductCopy:
    """Written copy for a product and one of its photos.

    values are picks from the values an attribute already has. facts are free text
    per attribute, stored as a value of that attribute when the copy is applied.
    """

    name: str
    description: str
    long_description: str
    alt: str
    category: Category | None
    values: list[AttributeValue]
    facts: dict[Attribute, str]


def publish_product(*, product: Product) -> Product:
    """Make the product visible and searchable in the store.

    A product page needs something to sell, words, a place in the catalogue and a
    photo, so a product lacking one stays hidden.

    Args:
        product: Product to publish; saved in place.

    Returns:
        The same product instance.

    Raises:
        ProductHasNoVariantsError: when the product has no variants.
        ProductHasNoDescriptionError: when its short description is empty.
        ProductHasNoCategoryError: when it is in no category.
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
    """Hide the product from the store and make it unavailable to carts.

    Args:
        product: Product to hide; saved in place.

    Returns:
        The same product instance.
    """
    product.is_published = False
    product.save(update_fields=["is_published", "last_updated_at"])
    logger.info("Product %s unpublished", product.pk)
    return product


def remember_product_slug(*, product: Product, old_slug: str) -> None:
    """Send the address a product had before its slug changed on to the product.

    Args:
        product: Product with its new slug saved.
        old_slug: The slug it had; nothing is kept when empty or unchanged.
    """
    _remember_slug(target={"product": product}, old_slug=old_slug, slug=product.slug)


def remember_category_slug(*, category: Category, old_slug: str) -> None:
    """Send the address a category had before its slug changed on to the category.

    Args:
        category: Category with its new slug saved.
        old_slug: The slug it had; nothing is kept when empty or unchanged.
    """
    _remember_slug(target={"category": category}, old_slug=old_slug, slug=category.slug)


def set_default_variant(*, variant: ProductVariant) -> ProductVariant:
    """Make the variant its product's single default.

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
    """Rewrite the search text of the published products that carry a row's name.

    Call it after the name changed, so the whole catalogue is not rewritten for
    an edit that reaches a few products.

    Args:
        category: Its own products and those of its direct subcategories, which
            are indexed under their parent's name too.
        attribute: The products that have one of its values.
        value: The products that have it.

    Returns:
        The number of products written.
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
    """Rewrite the search_vector and search_words of products from their text.

    The name weighs most, then the category with its parent and the filterable attribute
    values, then the description. search_words holds the vector's words as text.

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
    """Fetch url with a blocking 30 s urlopen and store it as the image at position.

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
        ValueError: for a URL that is not http or https, or a file over 50 MB.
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
    """Swap a product photo for an enlarged copy and keep the first photo as original.

    Nothing is deleted: the replaced file and its renditions stay in storage, so
    links to them keep working. A failure while the renditions are made leaves the
    image on the photo it had.

    Args:
        image: Product photo to replace.
        photo: Enlarged photo; stored as a JPEG through the image field, which
            shrinks one that is over its size limit.
        upscaler: Name of what enlarged the photo, kept on the image.

    Returns:
        The image on its new file, with every rendition made.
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
    """Make every rendition of a product photo that storage does not have yet.

    Args:
        image: Product photo whose file is in storage.

    Returns:
        The same image instance.

    Raises:
        OSError: when the stored file is missing or is not an image.
    """
    model = type(image)
    for name in dir(model):
        if isinstance(getattr(model, name, None), ImageSpecField):
            getattr(image, name).generate()
    return image


def get_free_product_slugs(*, names: list[str]) -> list[str]:
    """Return an unused product slug per name: the name slugified, numbered when taken.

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
    """Give a product written copy and keep what was written by hand.

    The name and slug change only on a product that was never published: while its
    name is still the one its slug was made from and nothing wrote it before, or
    with force. The supplier's name is kept as original_name. Both descriptions,
    the category and each attribute are filled where empty, and the photo's alt
    text is replaced while it is still a name of the product; force replaces them
    all. A copy without a category never clears one.

    Args:
        product: Product to write; read again and row-locked inside the call.
        image: Photo of the product that copy.alt describes; None leaves every
            alt text alone.
        copy: What to write.
        writer: Name of what wrote the copy, kept on the product.
        force: Replace fields that already have a value.

    Returns:
        The product as saved.

    Raises:
        Product.DoesNotExist: when the product was deleted meanwhile.
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute gets several values.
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
    """Point old_slug at the target, the one row keyed by its field name.

    The newest owner of an old slug wins, and a redirect from slug is dropped,
    since the target now answers there itself.
    """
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
    """Return the slug a product name gives before any numbering."""
    return slugify(name) or EMPTY_NAME_SLUG


def _is_slug_of_name(*, slug: str, name: str) -> bool:
    """Tell whether the slug is the name's own, numbered or not."""
    base = _name_slug(name=name)
    return slug == base or (
        slug.startswith(f"{base}-") and slug[len(base) + 1 :].isdecimal()
    )


def _fact_values(*, facts: dict[Attribute, str]) -> list[AttributeValue]:
    """Return one value per fact, found by the slug of its text or created."""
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
