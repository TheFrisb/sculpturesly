import logging
from collections.abc import Iterable

from django.db import transaction
from django.db.models import Max, QuerySet
from django.utils.text import slugify

from catalog.models import (
    Attribute,
    AttributeValue,
    Collection,
    CollectionProduct,
    Product,
)
from catalog.services import add_attribute_value
from tagging.exceptions import TagHasNoAttributeError, UnusableTagError
from tagging.models import ProductTag, Tag

logger = logging.getLogger(__name__)

Source = ProductTag.Source
NAME_LENGTH = Tag._meta.get_field("name").max_length
SLUG_LENGTH = Tag._meta.get_field("slug").max_length


def get_tag(*, kind: str, name: str) -> Tag:
    """Return the tag of a kind with this name, making it when there is none.

    Two names are the same tag when they give the same slug, so "Art Deco" finds
    "art deco".

    Raises:
        UnusableTagError: when the kind does not exist or the name has no letter
            or digit.
    """
    name = " ".join(name.split())[:NAME_LENGTH]
    slug = slugify(name)[:SLUG_LENGTH]
    if kind not in Tag.Kind.values or not slug:
        raise UnusableTagError(name=f"{kind}: {name}")
    tag, _ = Tag.objects.get_or_create(kind=kind, slug=slug, defaults={"name": name})
    return tag


def set_product_tags(
    *, product: Product, tags: Iterable[tuple[str, str]], source: str
) -> list[Tag]:
    """Replace the tags one source gave a product.

    Tags the other source gave stay, and a tag both name stays with the source
    that gave it first.

    Args:
        product: Saved product.
        tags: The complete new set from this source, as (kind, name).
        source: A ProductTag.Source.

    Returns:
        The tags named, in the order given and without repeats.

    Raises:
        UnusableTagError: when a kind does not exist or a name has no letter or
            digit.
    """
    with transaction.atomic():
        found = (get_tag(kind=kind, name=name) for kind, name in tags)
        wanted = list({tag.pk: tag for tag in found}.values())
        ProductTag.objects.filter(product=product, source=source).exclude(
            tag__in=wanted
        ).delete()
        ProductTag.objects.bulk_create(
            [ProductTag(product=product, tag=tag, source=source) for tag in wanted],
            ignore_conflicts=True,
        )
    return wanted


def replace_product_tags(
    *, product: Product, rows: Iterable[tuple[str, str, str, str]]
) -> list[Tag]:
    """Make a product's tags exactly the rows given, whatever their source.

    Args:
        product: Saved product.
        rows: Each tag as (kind, slug, name, source). A tag that exists keeps the
            name it has.
    """
    with transaction.atomic():
        sources = {}
        for kind, slug, name, source in rows:
            tag, _ = Tag.objects.get_or_create(
                kind=kind, slug=slug, defaults={"name": name}
            )
            sources[tag] = source
        ProductTag.objects.filter(product=product).exclude(
            tag__in=list(sources)
        ).delete()
        for tag, source in sources.items():
            ProductTag.objects.update_or_create(
                product=product, tag=tag, defaults={"source": source}
            )
    return list(sources)


def tag_products(*, products: QuerySet[Product], kind: str, name: str) -> int:
    """Give every product among products a tag, as staff.

    Returns:
        The number of products that did not have the tag before.

    Raises:
        UnusableTagError: when the kind does not exist or the name has no letter
            or digit.
    """
    tag = get_tag(kind=kind, name=name)
    ids = list(products.exclude(tags=tag).values_list("pk", flat=True))
    ProductTag.objects.bulk_create(
        [ProductTag(product_id=pk, tag=tag, source=Source.STAFF) for pk in ids],
        ignore_conflicts=True,
    )
    logger.info("Tag %s added to %s products", tag.pk, len(ids))
    return len(ids)


def untag_products(*, products: QuerySet[Product], kind: str, name: str) -> int:
    """Take a tag off every product among products, whoever gave it.

    Returns:
        The number of products that had the tag.
    """
    count, _ = ProductTag.objects.filter(
        product_id__in=products.values("pk"),
        tag__kind=kind,
        tag__slug=slugify(name)[:SLUG_LENGTH],
    ).delete()
    logger.info("A tag taken off %s products", count)
    return count


def merge_tags(*, tags: QuerySet[Tag], kind: str, name: str) -> Tag:
    """Move the products of tags to one tag and delete the others.

    Args:
        tags: Tags to merge; the target may be among them.
        kind: Kind of the target tag.
        name: Name of the target tag, which is made when there is none.

    Returns:
        The target tag. A product counts as tagged by staff when staff gave it
        any of the merged tags.

    Raises:
        UnusableTagError: when the kind does not exist or the name has no letter
            or digit.
    """
    with transaction.atomic():
        into = get_tag(kind=kind, name=name)
        others = Tag.objects.filter(pk__in=tags.values("pk")).exclude(pk=into.pk)
        links = ProductTag.objects.filter(tag__in=others)
        by_staff = set(
            links.filter(source=Source.STAFF).values_list("product_id", flat=True)
        )
        ProductTag.objects.bulk_create(
            [
                ProductTag(
                    product_id=pk,
                    tag=into,
                    source=Source.STAFF if pk in by_staff else Source.MODEL,
                )
                for pk in set(links.values_list("product_id", flat=True))
            ],
            ignore_conflicts=True,
        )
        count, _ = others.delete()
    logger.info("Tags merged into tag %s, %s rows deleted", into.pk, count)
    return into


def use_as_filter_value(*, tag: Tag, name: str = "") -> int:
    """Give a tag's products a value of the attribute named like the tag's kind.

    Args:
        tag: Tag whose products gain the value.
        name: Name of the value, which is added to the end of the attribute's list
            when it has none with that slug. Empty uses the tag's name.

    Returns:
        The number of products that gained the value; catalog.services
        add_attribute_value says which may take it.

    Raises:
        TagHasNoAttributeError: when no attribute has the tag's kind as its slug.
        UnusableTagError: when the name has no letter or digit.
    """
    attribute = Attribute.objects.filter(slug=tag.kind).first()
    if attribute is None:
        raise TagHasNoAttributeError(kind=tag.kind, tag=tag)
    name = " ".join(name.split()) or tag.name[:1].upper() + tag.name[1:]
    slug = slugify(name)
    if not slug:
        raise UnusableTagError(name=name)
    with transaction.atomic():
        value = AttributeValue.objects.filter(attribute=attribute, slug=slug).first()
        if value is None:
            last = attribute.values.aggregate(last=Max("sortable_order"))["last"]
            value = AttributeValue.objects.create(
                attribute=attribute,
                name=name,
                slug=slug,
                sortable_order=0 if last is None else last + 1,
            )
        return add_attribute_value(
            products=Product.objects.filter(tags=tag), value=value
        )


def make_collection(*, tag: Tag) -> Collection:
    """Return the collection named after a tag, holding at least the tag's products.

    The collection whose slug is the tag's gains the products it lacks; when there
    is none, an unpublished one is made. No product is taken out, and new ones come
    without a place of their own, so they fall in the Featured order.
    """
    with transaction.atomic():
        collection, _ = Collection.objects.get_or_create(
            slug=tag.slug, defaults={"name": tag.name[:1].upper() + tag.name[1:]}
        )
        held = CollectionProduct.objects.filter(collection=collection)
        CollectionProduct.objects.bulk_create(
            CollectionProduct(collection=collection, product_id=pk)
            for pk in Product.objects.filter(tags=tag)
            .exclude(pk__in=held.values("product_id"))
            .values_list("pk", flat=True)
        )
    logger.info("Collection %s filled from tag %s", collection.pk, tag.pk)
    return collection
