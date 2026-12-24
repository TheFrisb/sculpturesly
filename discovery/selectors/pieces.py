from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Count, Exists, F, OuterRef, Q, QuerySet, Subquery, Value
from django.db.models.functions import Abs, Coalesce

from catalog.models import (
    AttributeValue,
    Category,
    Collection,
    Product,
    ProductAttributeValue,
)
from catalog.selectors import (
    ProductDetail,
    get_exact_names,
    get_value_collections,
    list_products,
)
from discovery.selectors.filters import KIND_KEY
from discovery.selectors.pages import (
    ROOMS_GROUP,
    SUBJECT_KEY,
    PageLink,
    get_all_label,
    get_collection_condition,
    get_more_label,
    get_page_url,
    list_line_products,
    list_open_collections,
)
from suppliers.selectors import annotate_sold_out

SIMILAR_LIMIT = 4
ROOM_LIMIT = 2
SAME_PIECE_PRICE_RATIO = 3


@dataclass(frozen=True, slots=True)
class FactValue:
    """A value of a fact, with the address of its page or an empty one."""

    name: str
    url: str


@dataclass(frozen=True, slots=True)
class Fact:
    """A line of the facts of a piece, such as Subject: Horses."""

    name: str
    values: list[FactValue]


@dataclass(frozen=True, slots=True)
class SimilarPieces:
    """Pieces in stock that share something with another one.

    name says what, such as "More horses", and whole opens the page with all of them.
    """

    name: str
    products: list[Product]
    whole: PageLink


@dataclass(frozen=True, slots=True)
class PieceLinks:
    """Where the page of a piece leads.

    close are the pieces in stock that come nearest to a sold-out one, and empty for a
    piece that can be bought. similar never repeats them.
    """

    facts: list[Fact]
    close: list[Product]
    similar: SimilarPieces | None


def get_piece_links(
    *, detail: ProductDetail, path: Sequence[Category], is_available: bool
) -> PieceLinks:
    """Return the facts of a piece with their pages, and the pieces to go on to.

    Args:
        path: The active categories of the piece from the theme down.
        is_available: Whether the shown variant can be bought.
    """
    values = [value for row in detail.attributes for value in row.values]
    pages = get_value_collections(values=values)
    close = [] if is_available else _list_close(detail=detail)
    return PieceLinks(
        facts=_list_facts(detail=detail, pages=pages),
        close=close,
        similar=_get_similar(detail=detail, path=path, pages=pages, shown=close),
    )


def list_rooms(*, product: Product) -> list[Collection]:
    """Return the first ROOM_LIMIT rooms that a listed piece belongs to."""
    rooms = (
        list_open_collections()
        .filter(group__slug=ROOMS_GROUP)
        .select_related(None)
        .select_related("opens_category", "opens_collection")
        .prefetch_related("lines__categories", "lines__values")
    )
    conditions = {
        f"is_in_{room.pk}": get_collection_condition(collection=room) for room in rooms
    }
    if not conditions:
        return []
    row = (
        list_line_products()
        .filter(pk=product.pk)
        .order_by()
        .annotate(**conditions)
        .values(*conditions)
        .first()
    )
    if row is None:
        return []
    return [room for room in rooms if row[f"is_in_{room.pk}"]][:ROOM_LIMIT]


def _list_facts(*, detail: ProductDetail, pages: dict[int, Collection]) -> list[Fact]:
    """Return the filter values of a piece, but its kind, and the rooms it suits."""
    facts = []
    for row in detail.attributes:
        if row.attribute.slug == KIND_KEY:
            continue
        exact = get_exact_names(values=row.values)
        facts.append(
            Fact(
                name=row.attribute.name,
                values=[
                    FactValue(name=value.name, url=_value_url(pages.get(value.pk)))
                    for value in row.values
                    if value.name in exact
                ],
            )
        )
    rooms = list_rooms(product=detail.product)
    if rooms:
        values = [
            FactValue(name=room.name, url=get_page_url(page=room)) for room in rooms
        ]
        facts.append(Fact(name="Room", values=values))
    return facts


def _value_url(page: Collection | None) -> str:
    """Return the address of the page of a value, or "" when it holds a single piece."""
    if page is None or page.stock_count < 2:
        return ""
    return get_page_url(page=page)


def _get_similar(
    *,
    detail: ProductDetail,
    path: Sequence[Category],
    pages: dict[int, Collection],
    shown: Sequence[Product],
) -> SimilarPieces | None:
    """Return pieces in stock with the same subject, or else of the same category.

    The first subject with SIMILAR_LIMIT other pieces decides, then the subcategory,
    then the theme. The pieces that share most subjects come first, then those of the
    same material, then the nearest price.
    """
    others = _rank(detail=detail).exclude(pk__in=[product.pk for product in shown])
    found = None
    for page, products in _similar_pages(
        detail=detail, path=path, pages=pages, products=others
    ):
        rows = list(
            products.order_by(
                "-shared_subjects", "-is_same_material", "price_gap", "pk"
            )[:SIMILAR_LIMIT]
        )
        if rows and (found is None or len(rows) > len(found.products)):
            found = SimilarPieces(
                name=get_more_label(page=page),
                products=rows,
                whole=PageLink(
                    name=get_all_label(page=page),
                    url=get_page_url(page=page),
                    line="",
                    photo=None,
                ),
            )
        if len(rows) == SIMILAR_LIMIT:
            break
    return found


def _similar_pages(
    *,
    detail: ProductDetail,
    path: Sequence[Category],
    pages: dict[int, Collection],
    products: QuerySet[Product],
) -> Iterator[tuple[Category | Collection, QuerySet[Product]]]:
    """Yield the pages that a piece belongs to, each with the products it holds.

    Of its subjects the one that is also its category comes first, so that a dancer
    leads to dancers and not to women.
    """
    subjects = [value for value in _subjects(detail=detail) if value.pk in pages]
    own = detail.product.category_id
    subjects.sort(key=lambda value: pages[value.pk].opens_category_id != own)
    for subject in subjects:
        holding = ProductAttributeValue.objects.filter(value=subject)
        yield pages[subject.pk], products.filter(pk__in=holding.values("product"))
    for category in reversed(path):
        listed = list_products(category=category).order_by()
        yield category, products.filter(pk__in=listed.values("pk"))


def _list_close(*, detail: ProductDetail) -> list[Product]:
    """Return the pieces in stock that come nearest to a sold-out one.

    The same name in another size comes first, then the same subject in the same
    material, the same subject, and the same category, each by the nearest price. A
    piece that shares none of these is not close. Beyond SAME_PIECE_PRICE_RATIO times
    the price, up or down, a name is only shared by chance.
    """
    product = detail.product
    price = _get_price(detail=detail)
    is_same_name = Q(
        name__iexact=product.name,
        min_price__range=(
            price / SAME_PIECE_PRICE_RATIO,
            price * SAME_PIECE_PRICE_RATIO,
        ),
    )
    is_beside = Q(category_id=product.category_id)
    showing = ProductAttributeValue.objects.filter(value__in=_subjects(detail=detail))
    return list(
        _rank(detail=detail)
        .filter(is_same_name | is_beside | Q(pk__in=showing.values("product")))
        .annotate(
            is_same_name=is_same_name,
            is_same_kind=Q(shared_subjects__gt=0, is_same_material=True),
            is_beside=is_beside,
        )
        .order_by(
            "-is_same_name",
            "-is_same_kind",
            "-shared_subjects",
            "-is_beside",
            "-is_same_material",
            "price_gap",
            "pk",
        )[:SIMILAR_LIMIT]
    )


def _rank(*, detail: ProductDetail) -> QuerySet[Product]:
    """Return the other products in stock with what each shares with a piece.

    They carry shared_subjects, is_same_material and price_gap. A product that
    is_out_of_collections is not among them.
    """
    held = ProductAttributeValue.objects.filter(product=OuterRef("pk"))
    shared = (
        held.filter(value__in=_subjects(detail=detail))
        .order_by()
        .values("product")
        .annotate(count=Count("pk"))
        .values("count")
    )
    price = _get_price(detail=detail)
    return (
        annotate_sold_out(products=list_products().exclude(pk=detail.product.pk))
        .filter(is_sold_out=False, is_out_of_collections=False)
        .annotate(
            shared_subjects=Coalesce(Subquery(shared), 0),
            is_same_material=Exists(held.filter(value__in=detail.materials)),
            price_gap=Abs(F("min_price") - Value(price)),
        )
    )


def _get_price(*, detail: ProductDetail) -> Decimal:
    """Return the price of the shown variant, or 0 without one."""
    return detail.variant.price if detail.variant is not None else Decimal(0)


def _subjects(*, detail: ProductDetail) -> list[AttributeValue]:
    """Return the values of the subject of a piece."""
    return [
        value
        for row in detail.attributes
        if row.attribute.slug == SUBJECT_KEY
        for value in row.values
    ]
