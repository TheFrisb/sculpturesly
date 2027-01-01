import logging
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from django.contrib.postgres.search import SearchVector
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import (
    OuterRef,
    Q,
    QuerySet,
    StringAgg,
    Subquery,
    Value,
)
from django.utils import timezone
from django.utils.text import slugify
from PIL import Image

from catalog.exceptions import (
    AttributeNotAssignedError,
    AttributeValueInUseError,
    CategoryCycleError,
    CollectionCycleError,
    CollectionTargetError,
    DuplicateVariantError,
    ProductHasNoCategoryError,
    ProductHasNoDescriptionError,
    ProductHasNoPhotoError,
    ProductHasNoVariantsError,
    RequiredAttributeMissingError,
    SearchWordTakenError,
    SingleValueAttributeError,
)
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
    SearchEntry,
    SearchWord,
    VariantAttributeValue,
)
from catalog.selectors import (
    KIND_SLUG,
    get_category_path,
    get_value_collections,
)
from common.images import generate_renditions
from common.search import SEARCH_CONFIG, search_key
from common.slugs import find_by_slug, list_redirects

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
        BusinessError: when it lacks a variant, a short description, a category or a
            photo.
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


def unpublish_product(
    *, product: Product, replaced_by: Product | None = None
) -> Product:
    """Hide the product from the store and make it unavailable to carts.

    Args:
        replaced_by: Piece that its address leads to from now on; None keeps the one
            it has.
    """
    product.is_published = False
    if replaced_by is not None:
        product.replaced_by = replaced_by
    product.save(update_fields=["is_published", "replaced_by", "last_updated_at"])
    logger.info("Product %s unpublished", product.pk)
    return product


def set_products_adult(*, products: QuerySet[Product], is_adult: bool) -> int:
    """Mark the products as adult, or clear the mark.

    An adult product is left out of listings, search, the sitemap and the Meta and
    TikTok feeds; its page still opens by link.

    Returns:
        The number of products whose mark changed.
    """
    changed = products.exclude(is_adult=is_adult)
    ids = list(changed.values_list("pk", flat=True))
    changed.update(is_adult=is_adult, last_updated_at=timezone.now())
    logger.info(
        "Products set to is_adult=%s: %s", is_adult, ", ".join(map(str, ids)) or "none"
    )
    return len(ids)


def set_products_tier(*, products: QuerySet[Product], tier: Product.Tier) -> int:
    """Move the products to a tier of the Featured order.

    Returns:
        The number of products whose tier changed.
    """
    changed = products.exclude(tier=tier)
    ids = list(changed.values_list("pk", flat=True))
    changed.update(tier=tier, last_updated_at=timezone.now())
    logger.info(
        "Products moved to tier %s: %s", tier.value, ", ".join(map(str, ids)) or "none"
    )
    return len(ids)


def delete_attribute_values(*, values: QuerySet[AttributeValue]) -> int:
    """Take the values off every product and variant that has them, and delete them.

    A value in use cannot be deleted any other way. Rows that belong to a value are
    deleted with it, such as the craft text of a material. The search vectors of the
    products that had one are refreshed. Nothing checks that a required attribute
    keeps a value.

    Returns:
        The number of values deleted.

    Raises:
        AttributeValueInUseError: when a line of a collection names one of them;
            nothing is deleted then.
    """
    uses = CollectionLineValue.objects.filter(value__in=values).select_related(
        "value", "line__collection"
    )
    if uses:
        raise AttributeValueInUseError(
            values=", ".join(sorted({str(use.value) for use in uses})),
            collections=", ".join(sorted({str(use.line.collection) for use in uses})),
        )
    names = {
        pk: f"{attribute}/{slug}"
        for pk, attribute, slug in values.values_list("pk", "attribute__slug", "slug")
    }
    ids = list(names)
    chosen = ProductAttributeValue.objects.filter(value_id__in=ids)
    product_ids = list(chosen.values_list("product_id", flat=True).distinct())
    with transaction.atomic():
        chosen.delete()
        VariantAttributeValue.objects.filter(value_id__in=ids).delete()
        _, deleted = AttributeValue.objects.filter(pk__in=ids).delete()
        update_search_vectors(products=Product.objects.filter(pk__in=product_ids))
    logger.info(
        "Attribute values taken off %s products and deleted: %s; rows deleted: %s",
        len(product_ids),
        ", ".join(names.values()) or "none",
        deleted,
    )
    return len(ids)


def make_value_collections(
    *, attribute: Attribute, values: Iterable[AttributeValue] | None = None
) -> list[Collection]:
    """Give the values of a filter pages of their own, if the filter has a group.

    A value that get_value_collections finds a page for is left alone, and so is one
    whose page was taken offline. A new page is published, holds the pieces with the
    value and takes the value's place and group as its place and section. Its slug is
    the value's, with the filter's before it where a collection elsewhere has that one
    or had it before.

    Args:
        values: Values of the filter that are new to it. None takes all of them, for a
            filter that has just got its group.

    Returns:
        The collections made.
    """
    group = getattr(attribute, "collection_group", None)
    if group is None:
        return []
    made = []
    if values is None:
        values = AttributeValue.objects.filter(attribute=attribute)
    values = list(values)
    pages = get_value_collections(values=values)
    slugs = [value.slug for value in values]
    taken = {
        *Collection.objects.filter(slug__in=slugs)
        .exclude(group=group)
        .values_list("slug", flat=True),
        *list_redirects(model=Collection)
        .filter(old_slug__in=slugs)
        .exclude(collection__group=group)
        .values_list("old_slug", flat=True),
    }
    with transaction.atomic():
        for value in values:
            if value.pk in pages:
                continue
            slug = value.slug
            if slug in taken:
                slug = f"{attribute.slug}-{slug}"
            if find_by_slug(rows=Collection.objects.all(), slug=slug) is not None:
                continue
            collection = Collection.objects.create(
                slug=slug,
                name=value.name,
                group=group,
                section=value.group,
                sortable_order=value.sortable_order,
                is_published=True,
            )
            line = CollectionLine.objects.create(collection=collection)
            CollectionLineValue.objects.create(line=line, value=value)
            made.append(collection)
    if made:
        logger.info(
            "Collections made for new values of attribute %s: %s",
            attribute.pk,
            ", ".join(str(collection.pk) for collection in made),
        )
    return made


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


def set_default_variant(*, variant: ProductVariant) -> ProductVariant:
    """Make the variant its product's only default."""
    with transaction.atomic():
        ProductVariant.objects.filter(
            product_id=variant.product_id, is_default=True
        ).exclude(pk=variant.pk).update(is_default=False)
        variant.is_default = True
        variant.save(update_fields=["is_default", "last_updated_at"])
    logger.info(
        "Variant %s made the default of product %s", variant.pk, variant.product_id
    )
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
        values: The complete new set; values left out are removed.

    Raises:
        BusinessError: as check_product_attribute_values does.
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
        product: Reloaded and row-locked inside the call.
        category: Category to move it to; None keeps the one it has.
        values: The complete new set for attributes.
        attributes: Attributes whose values are replaced; the product's values of
            every other attribute stay.

    Returns:
        The reloaded product, as saved.

    Raises:
        Product.DoesNotExist: when the product no longer exists.
        AttributeNotAssignedError: when a value's attribute is not a product
            attribute of the product type.
        SingleValueAttributeError: when a dropdown attribute has several values.
        RequiredAttributeMissingError: when a required attribute has no value.
    """
    with transaction.atomic():
        product = Product.objects.select_for_update().get(pk=product.pk)
        kept = product.attribute_values.exclude(attribute__in=list(attributes))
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
        values: The complete new set; values left out are removed.

    Raises:
        BusinessError: as check_variant_attribute_values does.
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
    """Move the category under parent.

    Args:
        category: Category to move; saved in place.
        parent: New parent; None is the top level.

    Raises:
        CategoryCycleError: when parent is the category itself or one of its
            descendants.
    """
    check_category_parent(category=category, parent=parent)
    category.parent = parent
    category.save(update_fields=["parent", "last_updated_at"])
    return category


def check_collection_parent(
    *, collection: Collection, parent: Collection | None
) -> None:
    """Check that parent is neither the collection nor one of the narrower ones.

    Args:
        collection: Collection to place; may be unsaved.
        parent: Proposed wider collection; None is none.

    Raises:
        CollectionCycleError: when the collection would come to belong to itself.
    """
    seen: set[int] = set()
    wider = parent
    while wider is not None and wider.pk not in seen:
        if wider == collection:
            raise CollectionCycleError(collection=collection)
        seen.add(wider.pk)
        wider = wider.parent


def check_collection_target(
    *, collection: Collection, target: Category | Collection | None
) -> None:
    """Check that a collection can lead to target in place of a page of its own.

    Args:
        collection: Collection that is to lead there; may be unsaved.
        target: Proposed page; None is none.

    Raises:
        CollectionTargetError: when a collection would lead to one that leads on, or
            to itself.
    """
    if target is None:
        return
    if isinstance(target, Collection) and (
        target.opens_category_id is not None or target.opens_collection_id is not None
    ):
        raise CollectionTargetError(collection=target)
    is_led_to = (
        collection.pk is not None
        and Collection.objects.filter(opens_collection=collection).exists()
    )
    if target == collection or is_led_to:
        raise CollectionTargetError(collection=collection)


def update_search_vectors_of(
    *, attribute: Attribute | None = None, value: AttributeValue | None = None
) -> int:
    """Refresh the search vectors of the published products indexed under a row's name.

    Call after the name is saved, or after the filter gets or loses its index page.
    Arguments combine with AND; without any, every published product is refreshed.

    Args:
        attribute: Selects the products with any value of it.
        value: Selects the products with this value.

    Returns:
        The number of products updated.
    """
    products = Product.objects.filter(is_published=True)
    chosen = ProductAttributeValue.objects.all()
    if attribute is not None:
        chosen = chosen.filter(value__attribute=attribute)
    if value is not None:
        chosen = chosen.filter(value=value)
    if attribute is not None or value is not None:
        products = products.filter(pk__in=chosen.values("product"))
    return update_search_vectors(products=products)


def update_search_vectors(*, products: QuerySet[Product]) -> int:
    """Rebuild the search_vector of products.

    Weights: A for the name, B for the kind of piece and the values of the filters
    that have pages of their own, D for the description. The name of a value that
    joins two things is left out, because a search for one of them would also bring
    the pieces of the other: its parts are search words instead.

    Args:
        products: Plain Product queryset, without annotations.

    Returns:
        The number of products updated.
    """
    values = ProductAttributeValue.objects.filter(
        Q(value__attribute__slug=KIND_SLUG)
        | Q(value__attribute__collection_group__isnull=False),
        product=OuterRef("pk"),
    )
    names = (
        values.exclude(value__name__regex="[&,]")
        .order_by()
        .values("product")
        .annotate(names=StringAgg("value__name", delimiter=Value(" ")))
        .values("names")
    )
    return products.update(
        search_vector=SearchVector("name", weight="A", config=SEARCH_CONFIG)
        + SearchVector(Subquery(names), weight="B", config=SEARCH_CONFIG)
        + SearchVector("description", weight="D", config=SEARCH_CONFIG)
    )


def set_search_words(
    *, entry: SearchEntry, words: Mapping[str, Iterable[str]]
) -> list[SearchWord]:
    """Replace the words of a search entry in the languages given.

    Spellings that a search cannot tell apart are kept once.

    Args:
        words: The words by SearchWord.Language. A language that is left out keeps
            its own.

    Raises:
        SearchWordTakenError: when another entry has one of the words; nothing is
            changed then.
    """
    check_search_words(entry=entry, words=words)
    rows = _read_search_words(words)
    with transaction.atomic():
        entry.words.filter(language__in=words).delete()
        made = SearchWord.objects.bulk_create(
            SearchWord(entry=entry, language=language, text=text, key=key)
            for (language, key), text in rows.items()
        )
    logger.info("Search entry %s has %s new words", entry.pk, len(made))
    return made


def check_search_words(
    *, entry: SearchEntry, words: Mapping[str, Iterable[str]]
) -> None:
    """Check that no other search entry has one of the words in the same language.

    Args:
        entry: The entry the words are for; it need not be saved.
        words: The words by SearchWord.Language.

    Raises:
        SearchWordTakenError: when another entry has one of them.
    """
    rows = _read_search_words(words)
    others = SearchWord.objects.exclude(entry_id=entry.pk).select_related("entry")
    for taken in others.filter(language__in=words, key__in={key for _, key in rows}):
        if (taken.language, taken.key) in rows:
            raise SearchWordTakenError(word=taken.text, entry=taken.entry.name)


def _read_search_words(
    words: Mapping[str, Iterable[str]],
) -> dict[tuple[str, str], str]:
    """Return the text of each word by its language and its search_key."""
    rows = {}
    for language, texts in words.items():
        for text in texts:
            if key := search_key(text):
                rows.setdefault((language, key), " ".join(text.split()))
    return rows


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
        Product.DoesNotExist: when the product was deleted during the download.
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

    The slugs come in the order of names; equal names get different ones. The former
    slug of a product is taken too, because it leads to that product.
    """
    if not names:
        return []
    bases = [_name_slug(name=name) for name in names]
    now, before = Q(), Q()
    for base in set(bases):
        now |= Q(slug__startswith=base)
        before |= Q(old_slug__startswith=base)
    taken = {
        *Product.objects.filter(now).values_list("slug", flat=True),
        *list_redirects(model=Product)
        .filter(before)
        .values_list("old_slug", flat=True),
    }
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
        writer: Name of the copy's author, stored on the product.
        force: Replace fields that already have a value.

    Returns:
        The reloaded product, as saved.

    Raises:
        Product.DoesNotExist: when the product no longer exists.
        BusinessError: as check_product_attribute_values does.
        IntegrityError: when another product takes the new slug at the same moment.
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


def replace_product_texts(
    *,
    product: Product,
    image: ProductImage,
    description: str,
    long_description: str,
    alt: str,
    writer: str,
) -> Product:
    """Replace a product's two descriptions and the alt text of one photo.

    Its name, address, category, attribute values and publish state stay as they are.

    Args:
        product: Product to update; reloaded and row-locked inside the call.
        image: Photo of the product that alt describes.
        writer: Name of the texts' author, stored on the product.

    Returns:
        The reloaded product, as saved, with its search vector refreshed.

    Raises:
        Product.DoesNotExist: when the product no longer exists.
    """
    with transaction.atomic():
        product = Product.objects.select_for_update().get(pk=product.pk)
        product.description = description
        product.long_description = long_description
        product.writer = writer
        product.save(
            update_fields=[
                "description",
                "long_description",
                "writer",
                "last_updated_at",
            ]
        )
        ProductImage.objects.filter(pk=image.pk, product=product).update(
            alt=alt, last_updated_at=timezone.now()
        )
        update_search_vectors(products=Product.objects.filter(pk=product.pk))
    return product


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
