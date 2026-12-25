from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import reduce
from operator import and_, or_
from urllib.parse import urlencode

from django.db.models import OuterRef, Q, QuerySet, Subquery
from django.urls import reverse
from django.utils import timezone

from catalog.models import (
    Category,
    Collection,
    CollectionGroup,
    CollectionLine,
    CollectionProduct,
    Product,
    ProductAttributeValue,
    ProductImage,
)
from catalog.selectors import get_category_branch_ids, list_products
from common.images import Picture
from discovery.selectors.ranges import PRICE_KEY, Span
from discovery.selectors.season import get_season
from shipping.selectors import list_parcel_variants
from suppliers.selectors import annotate_sold_out

SUBJECT_KEY = "subject"
SUBJECTS_GROUP = "subject"
ROOMS_GROUP = "rooms"

type Page = Category | Collection | CollectionGroup


@dataclass(frozen=True, slots=True)
class Photo:
    """The photo of a link. A cut-out sits padded in its tile, a styled one fills it."""

    picture: Picture
    is_styled: bool


@dataclass(frozen=True, slots=True)
class PageLink:
    """A link to a page of pieces, as the menus and the index pages show it.

    line says what the page holds and may be empty. photo is that of the page, or else
    of a piece on it; it is None while the page has neither.
    """

    name: str
    url: str
    line: str
    photo: Photo | None


@dataclass(frozen=True, slots=True)
class LinkSection:
    """Links that stand under one heading, which may be empty.

    whole is the link to the page that all of them belong to, or None.
    """

    name: str
    links: list[PageLink]
    whole: PageLink | None = None


def list_page_products(*, page: Page | None) -> QuerySet[Product]:
    """Return the listed products of a page of pieces, or all of them without one.

    An index page has the pieces of the collection that it lists.
    """
    if isinstance(page, CollectionGroup):
        page = page.listed_collection
    if isinstance(page, Collection):
        return list_collection_products(collection=page)
    return list_products(category=page)


def list_collection_products(*, collection: Collection) -> QuerySet[Product]:
    """Return the listed products of a collection as an unevaluated queryset.

    Which ones belong is read at once, by get_collection_product_ids.

    Returns:
        A list_products queryset with position: the place of a pinned product, None
        for the others.
    """
    position = CollectionProduct.objects.filter(
        collection=collection, product=OuterRef("pk")
    ).values("sortable_order")[:1]
    return (
        list_products()
        .filter(pk__in=get_collection_product_ids(collection=collection))
        .annotate(position=Subquery(position))
    )


def get_collection_product_ids(*, collection: Collection) -> list[int]:
    """Return the ids of the listed products that belong to a collection.

    A product belongs when it is pinned or fits at least one line. It fits a line when
    everything the line names holds: one of its categories or a subcategory of one, one
    of its values for each filter, the price, the size, the stock and the parcel. A line
    that names nothing holds nothing, and a product that is_out_of_collections belongs
    to none.
    """
    condition = get_collection_condition(collection=collection)
    fitting = list_line_products().filter(condition).order_by("pk")
    return list(fitting.values_list("pk", flat=True))


def get_collection_condition(
    *,
    collection: Collection,
    children: Mapping[int | None, Sequence[int]] | None = None,
) -> Q:
    """Return the condition on list_line_products that the pieces of a collection meet.

    They are pinned or fit one of its lines.

    Args:
        children: What read_category_children returned, to read it once for many
            collections.
    """
    pinned = CollectionProduct.objects.filter(collection=collection)
    return reduce(
        or_,
        (
            get_line_condition(line=line, children=children)
            for line in collection.lines.all()
        ),
        Q(pk__in=pinned.values("product")),
    )


def list_line_products() -> QuerySet[Product]:
    """Return the listed products that a line of a collection can hold.

    They carry what get_line_condition goes by: the lowest price, the size and whether
    they are sold out.
    """
    return annotate_sold_out(
        products=list_products().filter(is_out_of_collections=False)
    )


def get_line_condition(
    *,
    line: CollectionLine,
    children: Mapping[int | None, Sequence[int]] | None = None,
) -> Q:
    """Return the condition on list_line_products that everything a line names holds.

    A line that names nothing holds nothing.

    Args:
        children: What read_category_children returned, or None to read it here.
    """
    conditions = _value_conditions(line=line)
    categories = [category.pk for category in line.categories.all()]
    if categories:
        ids = get_category_branch_ids(category_ids=categories, children=children)
        conditions.append(Q(category_id__in=ids))
    for field, low, high, scale in (
        ("min_price", line.price_from, line.price_below, 1),
        ("size_mm", line.size_from_cm, line.size_below_cm, 10),
    ):
        if low is not None:
            conditions.append(Q(**{f"{field}__gte": low * scale}))
        if high is not None:
            conditions.append(Q(**{f"{field}__lt": high * scale}))
    if line.is_in_stock:
        conditions.append(Q(is_sold_out=False))
    if line.is_parcel:
        conditions.append(Q(pk__in=list_parcel_variants().values("product")))
    return reduce(and_, conditions) if conditions else Q(pk__in=[])


def get_page_url(*, page: Page) -> str:
    """Return the address of a page of pieces.

    That of a collection that opens another page is the other page's, with the filters
    of get_opened_filters.
    """
    if isinstance(page, Category):
        return reverse("shop:category", args=[page.slug])
    if isinstance(page, CollectionGroup):
        return reverse("shop:collection-group", args=[page.slug])
    target = get_final_page(page=page)
    if target is page:
        return reverse("shop:collection", args=[page.slug])
    return add_filters(
        url=get_page_url(page=target), filters=get_opened_filters(page=page)
    )


def get_opened_filters(*, page: Page) -> dict[str, list[str]]:
    """Return the filters that a collection sets on the page that it opens.

    It is the highest price of its first line. One that opens its own page sets none.
    """
    if not isinstance(page, Collection) or get_final_page(page=page) is page:
        return {}
    line = next(iter(page.lines.all()), None)
    return get_line_filters(price_below=line.price_below if line else None)


def get_line_filters(*, price_below: Decimal | None) -> dict[str, list[str]]:
    """Return the filter that the highest price of a line sets, or none."""
    if price_below is None:
        return {}
    return {PRICE_KEY: [Span(low=0, high=int(price_below)).option]}


def add_filters(*, url: str, filters: Mapping[str, Sequence[str]]) -> str:
    """Return url with filters added to its query string."""
    if not filters:
        return url
    return f"{url}{'&' if '?' in url else '?'}{urlencode(filters, doseq=True)}"


def get_final_page(*, page: Page) -> Page:
    """Return the page that a collection opens instead of its own, or else page.

    A page that is offline is not opened: the collection then shows its own pieces.
    """
    if not isinstance(page, Collection):
        return page
    if page.opens_category is not None and page.opens_category.is_active:
        return page.opens_category
    if page.opens_collection is not None and page.opens_collection.is_published:
        return page.opens_collection
    return page


def list_open_collections() -> QuerySet[Collection]:
    """Return the published collections with enough pieces in stock to be listed.

    What get_page_link reads is loaded with them.
    """
    return (
        Collection.objects.filter(is_published=True, is_open=True)
        .select_related("cover", "opens_category", "opens_collection")
        .prefetch_related("lines")
    )


def list_open_groups() -> QuerySet[CollectionGroup]:
    """Return the groups with at least one collection of list_open_collections."""
    return CollectionGroup.objects.filter(
        pk__in=list_open_collections().order_by().values("group")
    )


def list_group_sections(*, group: CollectionGroup) -> list[LinkSection]:
    """Return the open collections of a group as links, by section in their order.

    Within a section those that the season puts first come before the others. A section
    whose links all open pages of one other group leads to all of that group: the gifts
    by interest lead to All subjects.
    """
    groups = {row.pk: row for row in list_open_groups()}
    listed = []
    for name, collections in read_group_sections(group=group).items():
        opened = {
            page.opens_collection.group_id if page.opens_collection else None
            for page in collections
        }
        shared = groups.get(opened.pop()) if len(opened) == 1 else None
        links = [get_page_link(page=page, name=page.short_name) for page in collections]
        listed.append(
            LinkSection(name=name, links=links, whole=get_group_link(group=shared))
        )
    return listed


def read_group_sections(*, group: CollectionGroup) -> dict[str, list[Collection]]:
    """Return the open collections of a group by section, as they stand on its page.

    The one whose pieces the page itself lists is left out.
    """
    first = get_season(today=timezone.localdate()).gifts
    sections = defaultdict(list)
    for collection in sorted(
        list_open_collections()
        .filter(group=group)
        .exclude(pk=group.listed_collection_id),
        key=lambda collection: collection.slug not in first,
    ):
        sections[collection.section].append(collection)
    return dict(sections)


def get_group_link(*, group: CollectionGroup | None) -> PageLink | None:
    """Return the link to all of a group, such as All subjects, or None without one."""
    if group is None:
        return None
    return PageLink(
        name=get_all_label(page=group),
        url=get_page_url(page=group),
        line="",
        photo=None,
    )


def list_theme_links(*, theme: Category) -> list[PageLink]:
    """Return the links to the pages of list_theme_pages."""
    return [get_page_link(page=page) for page in list_theme_pages(theme=theme)]


def list_theme_pages(*, theme: Category) -> list[Category | Collection]:
    """Return the open subcategories of a theme.

    A collection whose theme it is comes first, as Garden statues does under Garden.
    One that a theme shares, because a line of the collection names the theme, comes
    last.
    """
    return read_theme_pages(
        theme=theme,
        subcategories=Category.objects.filter(
            parent=theme, is_active=True, is_open=True
        ).select_related("cover"),
        collections=list_open_collections()
        .filter(theme__isnull=False)
        .prefetch_related("lines__categories"),
    )


def read_theme_pages(
    *,
    theme: Category,
    subcategories: Iterable[Category],
    collections: Iterable[Collection],
) -> list[Category | Collection]:
    """Return list_theme_pages from rows that are loaded.

    Args:
        subcategories: The open subcategories of any theme, in their order.
        collections: The open collections, with the categories of their lines.
    """
    own, shared = [], []
    for collection in collections:
        if collection.theme_id == theme.pk:
            own.append(collection)
        elif collection.theme_id is not None and any(
            theme in line.categories.all() for line in collection.lines.all()
        ):
            shared.append(collection)
    below = [row for row in subcategories if row.parent_id == theme.pk]
    return [*own, *below, *shared]


def get_all_label(*, page: Page) -> str:
    """Return the label of the link to a whole page, such as "All lamps"."""
    return page.all_label or f"All {_in_sentence(page.name)}"


def get_more_label(*, page: Page) -> str:
    """Return the heading over more of what a page holds, such as "More lamps"."""
    label = get_all_label(page=page)
    if label.startswith("All "):
        return f"More {label.removeprefix('All ')}"
    return f"More in {page.name}"


def is_subject_page(*, page: Page) -> bool:
    """Return whether a page is that of a subject, such as Horses."""
    if not isinstance(page, Collection) or page.group is None:
        return False
    attribute = page.group.attribute
    return attribute is not None and attribute.slug == SUBJECT_KEY


def get_page_link(*, page: Category | Collection, name: str = "") -> PageLink:
    """Return the link to a page, under its own name unless another one is given."""
    return PageLink(
        name=name or page.name,
        url=get_page_url(page=page),
        line=page.menu_line,
        photo=get_page_photo(page=page),
    )


def get_page_photo(*, page: Category | Collection) -> Photo | None:
    """Return the photo of a page, or else its cover, or None without either."""
    if page.picture:
        return Photo(picture=page.picture, is_styled=True)
    if page.cover is None:
        return None
    return Photo(picture=page.cover.picture, is_styled=page.cover.is_styled)


def get_product_photos(*, product_ids: Iterable[int]) -> dict[int, ProductImage]:
    """Return the photo that shows each product best in a small tile, by product id.

    That is its first cut-out, or else its first styled photo.
    """
    images = (
        ProductImage.objects.filter(product_id__in=product_ids)
        .order_by("product_id", "is_styled", "sortable_order", "pk")
        .distinct("product_id")
    )
    return {image.product_id: image for image in images}


def _value_conditions(*, line: CollectionLine) -> list[Q]:
    """Return a condition for each filter of which a line names values."""
    chosen = defaultdict(list)
    for value in line.values.all():
        chosen[value.attribute_id].append(value.pk)
    return [
        Q(
            pk__in=ProductAttributeValue.objects.filter(value_id__in=ids).values(
                "product"
            )
        )
        for ids in chosen.values()
    ]


def _in_sentence(name: str) -> str:
    """Return a name as it stands inside a sentence: "Dogs" becomes "dogs".

    One with a capital in a later word, such as Lady Justice, is a proper name.
    """
    first, *others = name.split()
    if any(word[0].isupper() for word in others):
        return name
    return " ".join([first.lower(), *others])
