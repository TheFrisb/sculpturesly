import logging
from collections import Counter, defaultdict
from collections.abc import Collection as Ids
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from django.db.models import Count

from catalog.models import (
    Category,
    Collection,
    CollectionProduct,
    ProductAttributeValue,
)
from catalog.selectors import list_products
from discovery.selectors import get_collection_product_ids, get_product_photos
from suppliers.selectors import annotate_sold_out

logger = logging.getLogger(__name__)

OPENS_AT = 10
CLOSES_BELOW = 6

type CountedPage = Category | Collection


@dataclass(frozen=True, slots=True)
class PageCount:
    """The pages that joined and left the menus, by the names they have there."""

    opened: list[str]
    closed: list[str]


@dataclass(frozen=True, slots=True)
class _Stock:
    """What the count reads about the listed products that are in stock.

    products holds their ids in the Featured order with the id of their category,
    left_out the ones that are kept out of collections, images the id of the photo that
    shows each best, and values how many values each has per attribute, by product and
    attribute id.
    """

    products: dict[int, int | None]
    left_out: set[int]
    images: dict[int, int]
    values: Counter[tuple[int, int]]


def count_pages() -> PageCount:
    """Count the pieces in stock on every category and collection page.

    Each page keeps its count and a cover, and joins the menus with OPENS_AT pieces or
    leaves them below CLOSES_BELOW. Between the two it stays as it is, so that it does
    not come and go with every sale.

    Returns:
        The pages that opened and closed.
    """
    stock = _read_stock()
    categories = list(Category.objects.all())
    collections = list(Collection.objects.prefetch_related("lines__values"))
    branches = _branches(categories=categories, stock=stock)
    changed: list[CountedPage] = [
        *_count(
            pages=categories,
            held={category.pk: branches[category.pk] for category in categories},
            stock=stock,
        ),
        *_count(
            pages=collections,
            held={
                collection.pk: get_collection_product_ids(collection=collection)
                for collection in collections
            },
            stock=stock,
        ),
    ]
    result = PageCount(
        opened=[page.name for page in changed if page.is_open],
        closed=[page.name for page in changed if not page.is_open],
    )
    logger.info(
        "Pages counted: %s, opened %s, closed %s",
        len(categories) + len(collections),
        len(result.opened),
        len(result.closed),
    )
    return result


def count_collection(*, collection: Collection) -> Collection:
    """Count the pieces in stock of one collection, as count_pages does for all.

    Call it after its lines or pinned products change, so that its page opens or
    closes without waiting for the night.
    """
    ids = get_collection_product_ids(collection=collection)
    _count(
        pages=[collection],
        held={collection.pk: ids},
        stock=_read_stock(product_ids=ids),
    )
    logger.info(
        "Collection %s counted: %s in stock", collection.pk, collection.stock_count
    )
    return collection


def _read_stock(*, product_ids: Iterable[int] | None = None) -> _Stock:
    """Read the listed products in stock, their photos and how many values they have.

    Args:
        product_ids: The products to look at; None for every listed one.
    """
    in_stock = annotate_sold_out(products=list_products()).filter(is_sold_out=False)
    if product_ids is not None:
        in_stock = in_stock.filter(pk__in=product_ids)
    rows = list(in_stock.values_list("pk", "category_id", "is_out_of_collections"))
    products = {pk: category_id for pk, category_id, _ in rows}
    left_out = {pk for pk, _, is_left_out in rows if is_left_out}
    photos = get_product_photos(product_ids=products)
    images = {product_id: photo.pk for product_id, photo in photos.items()}
    values = Counter(
        {
            (product_id, attribute_id): count
            for product_id, attribute_id, count in ProductAttributeValue.objects.filter(
                product_id__in=products
            )
            .values_list("product_id", "value__attribute_id")
            .annotate(Count("pk"))
        }
    )
    return _Stock(products=products, left_out=left_out, images=images, values=values)


def _branches(*, categories: Iterable[Category], stock: _Stock) -> dict[int, list[int]]:
    """Return the products in stock of each category and its active descendants."""
    parents = {category.pk: category for category in categories}
    branches = defaultdict(list)
    for product_id, category_id in stock.products.items():
        category = parents.get(category_id)
        seen = set()
        while category is not None and category.pk not in seen:
            seen.add(category.pk)
            branches[category.pk].append(product_id)
            category = parents.get(category.parent_id) if category.is_active else None
    return branches


def _count[T: CountedPage](
    *, pages: Sequence[T], held: dict[int, Ids[int]], stock: _Stock
) -> list[T]:
    """Store the count, the cover and the state of pages; return those that turned.

    A cover shows one page only while there are enough pieces to choose from, and the
    pages with a chosen piece choose first. The fields are written without touching
    last_updated_at, which tells a pull what an editor changed.
    """
    chosen = {page.pk: _chosen(page=page) for page in pages}
    used = set()
    dirty = []
    turned = []
    for page in sorted(pages, key=lambda page: not chosen[page.pk]):
        members = set(held[page.pk])
        in_stock = [pk for pk in stock.products if pk in members]
        count = len(in_stock)
        is_open = count >= OPENS_AT or (page.is_open and count >= CLOSES_BELOW)
        cover_id = _cover(
            page=page,
            chosen=chosen[page.pk],
            in_stock=in_stock,
            stock=stock,
            used=used,
        )
        used.add(cover_id)
        if (count, is_open, cover_id) == (
            page.stock_count,
            page.is_open,
            page.cover_id,
        ):
            continue
        if is_open != page.is_open:
            turned.append(page)
        page.stock_count, page.is_open, page.cover_id = count, is_open, cover_id
        dirty.append(page)
    if dirty:
        type(dirty[0]).objects.bulk_update(dirty, ["stock_count", "is_open", "cover"])
    return turned


def _chosen(*, page: CountedPage) -> list[int]:
    """Return the ids of the products an editor put first on a page, in their order.

    They are the pinned products of a collection, or the lead piece of a category.
    """
    if isinstance(page, Category):
        return [page.lead_product_id] if page.lead_product_id else []
    pinned = CollectionProduct.objects.filter(collection=page)
    return list(pinned.order_by("sortable_order").values_list("product_id", flat=True))


def _cover(
    *,
    page: CountedPage,
    chosen: Sequence[int],
    in_stock: Sequence[int],
    stock: _Stock,
    used: Ids[int | None],
) -> int | None:
    """Return the photo that stands for a page, or None without a piece in stock.

    The first of the chosen products in stock has it. Without one it is a product of the
    category that holds most pieces of the page, so that the page of dogs shows a dog
    and not a chess set with dogs, and of these the one with the fewest other values of
    the filters that the page is made of. A product that is kept out of collections
    comes last, and photos in used are passed over while others are left.
    """
    for pk in chosen:
        if pk in in_stock and pk in stock.images:
            return stock.images[pk]
    attributes = set()
    if isinstance(page, Collection):
        attributes = {
            value.attribute_id
            for line in page.lines.all()
            for value in line.values.all()
        }
    usual = Counter(stock.products[pk] for pk in in_stock).most_common(1)
    ranked = sorted(
        (pk for pk in in_stock if pk in stock.images),
        key=lambda pk: (
            pk in stock.left_out,
            stock.products[pk] != usual[0][0],
            sum(stock.values[pk, attribute] for attribute in attributes),
        ),
    )
    photos = [stock.images[pk] for pk in ranked]
    fresh = (photo for photo in photos if photo not in used)
    return next(fresh, photos[0] if photos else None)
