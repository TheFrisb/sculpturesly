import logging
from collections.abc import Iterable

from django.db import transaction
from django.db.models import Max, QuerySet
from django.utils import timezone
from django.utils.text import capfirst, slugify

from catalog.models import (
    Attribute,
    AttributeValue,
    Collection,
    CollectionProduct,
    Product,
)
from catalog.services import add_attribute_value, make_value_collections
from common.slugs import find_by_slug
from tagging.exceptions import TagHasNoAttributeError, UnusableTagError
from tagging.models import NAME_LENGTH, ProductTag, Tag

logger = logging.getLogger(__name__)

Source = ProductTag.Source


def get_tag(*, kind: str, name: str) -> Tag:
    """Return the tag of a kind with this name, making it when there is none.

    Two names are the same tag when they give the same slug, so "Art Deco" finds
    "art deco".

    Raises:
        UnusableTagError: when the kind does not exist or the name has no letter
            or digit.
    """
    name = _tag_name(name)
    slug = _tag_slug(name)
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
        tags: The complete new set from this source, as (kind, name).
        source: A ProductTag.Source.

    Returns:
        The tags named, in the order given and without repeats.

    Raises:
        UnusableTagError: as get_tag does.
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
        rows: Each tag as (kind, slug, name, source). A tag that exists keeps the
            name it has.
    """
    with transaction.atomic():
        sources = {}
        rows = list(rows)
        known = {
            (tag.kind, tag.slug): tag
            for tag in Tag.objects.filter(slug__in={row[1] for row in rows})
        }
        for kind, slug, name, source in rows:
            tag = known.get((kind, slug))
            if tag is None:
                tag, _ = Tag.objects.get_or_create(
                    kind=kind, slug=slug, defaults={"name": name}
                )
            sources[tag] = source
        ProductTag.objects.filter(product=product).exclude(
            tag__in=list(sources)
        ).delete()
        list(ProductTag.objects.select_for_update().filter(product=product))
        ProductTag.objects.bulk_create(
            [
                ProductTag(product=product, tag=tag, source=source)
                for tag, source in sources.items()
            ],
            update_conflicts=True,
            unique_fields=["product", "tag"],
            update_fields=["source", "last_updated_at"],
        )
    return list(sources)


def tag_products(*, products: QuerySet[Product], kind: str, name: str) -> int:
    """Give every product among products a tag, as staff.

    Returns:
        The number of products that did not have the tag before.

    Raises:
        UnusableTagError: as get_tag does.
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
    tag = Tag.objects.filter(kind=kind, slug=_tag_slug(name)).first()
    if tag is None:
        return 0
    count, _ = ProductTag.objects.filter(
        product_id__in=products.values("pk"), tag=tag
    ).delete()
    logger.info("Tag %s taken off %s products", tag.pk, count)
    return count


def merge_tags(*, tags: QuerySet[Tag], kind: str, name: str) -> Tag:
    """Move the products of tags to one tag and delete the others.

    Args:
        tags: Tags to merge; the target may be among them.
        name: Name of the target tag, which is made when there is none.

    Returns:
        The target tag. A product counts as tagged by staff when staff gave it
        any of the merged tags.

    Raises:
        UnusableTagError: as get_tag does.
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
                ProductTag(product_id=pk, tag=into, source=Source.MODEL)
                for pk in set(links.values_list("product_id", flat=True))
            ],
            ignore_conflicts=True,
        )
        ProductTag.objects.filter(tag=into, product_id__in=by_staff).update(
            source=Source.STAFF, last_updated_at=timezone.now()
        )
        merged = [str(tag) for tag in others]
        others.delete()
    logger.info(
        "Tags merged into tag %s and deleted: %s", into.pk, ", ".join(merged) or "none"
    )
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
    name = " ".join(name.split()) or capfirst(tag.name)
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
            make_value_collections(attribute=attribute, values=[value])
        return add_attribute_value(
            products=Product.objects.filter(tags=tag), value=value
        )


def make_collection(*, tag: Tag) -> Collection:
    """Return the collection named after a tag, holding at least the tag's products.

    The collection whose slug is or was the tag's gains the products it lacks; when
    there is none, an unpublished one is made. No product is taken out, and new ones
    come without a place of their own, so they fall in the Featured order.
    """
    with transaction.atomic():
        collection = find_by_slug(rows=Collection.objects.all(), slug=tag.slug)
        if collection is None:
            collection = Collection.objects.create(
                slug=tag.slug, name=capfirst(tag.name)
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


def _tag_name(name: str) -> str:
    """Return the name with single spaces, cut to NAME_LENGTH."""
    return " ".join(name.split())[:NAME_LENGTH]


def _tag_slug(name: str) -> str:
    """Return the slug that identifies the tag with this name."""
    return slugify(_tag_name(name))[:NAME_LENGTH]
