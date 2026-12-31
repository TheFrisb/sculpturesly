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
    ProductImage,
    ProductVariant,
)
from catalog.selectors import (
    ProductDetail,
    get_exact_names,
    get_value_collections,
    list_products,
    prefetch_materials,
)
from discovery.selectors.filters import KIND_KEY
from discovery.selectors.pages import (
    ROOMS_GROUP,
    SUBJECT_KEY,
    PageLink,
    PieceTraits,
    get_all_label,
    get_more_label,
    get_page_url,
    get_piece_traits,
    holds_piece,
    list_open_collections,
)
from suppliers.selectors import (
    annotate_sold_out,
    get_available_quantities,
    is_sellable,
)

SIMILAR_LIMIT = 4
ROOM_LIMIT = 2
OUTDOORS_KEY = "outdoors"
ALIKE_SIZE_RATIO = Decimal("1.4")
SAME_PIECE_PRICE_RATIO = 3
NAMESAKE_LIMIT = 11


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
class Namesake:
    """A variant of the same family as another piece, and its cut-out photo."""

    variant: ProductVariant
    image: ProductImage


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
    *,
    detail: ProductDetail,
    path: Sequence[Category],
    is_available: bool,
    shown: Sequence[Product] = (),
    traits: PieceTraits | None = None,
) -> PieceLinks:
    """Return the facts of a piece with their pages, and the pieces to go on to.

    Args:
        path: The active categories of the piece from the theme down.
        is_available: Whether the shown variant can be bought.
        shown: Pieces that stand elsewhere on the page and are left out of close and
            similar.
        traits: The answer of get_piece_traits, when the caller has it already.
    """
    values = [value for row in detail.attributes for value in row.values]
    pages = get_value_collections(values=values)
    close = [] if is_available else _list_close(detail=detail, shown=shown)
    return PieceLinks(
        facts=_list_facts(detail=detail, pages=pages, traits=traits),
        close=close,
        similar=_get_similar(
            detail=detail, path=path, pages=pages, shown=[*close, *shown]
        ),
    )


def list_namesakes(*, detail: ProductDetail) -> list[Namesake]:
    """Return the variants in stock of the same family as a piece, by height.

    They can differ in material as well as in height; those of unknown height come last.
    Up to NAMESAKE_LIMIT are looked at, and one without a cut-out photo is left out.
    """
    products = _rank(detail=detail).filter(_is_same_family(product=detail.product))
    variants = list(
        ProductVariant.objects.filter(product__in=products.order_by().values("pk"))
        .select_related("product__product_type")
        .prefetch_related(prefetch_materials("product__"))
        .order_by(F("height_mm").asc(nulls_last=True), "price", "pk")[:NAMESAKE_LIMIT]
    )
    quantities = get_available_quantities(variants=variants)
    photos: dict[int, ProductImage] = {}
    for image in (
        ProductImage.objects.filter(
            product__in=[variant.product for variant in variants], is_styled=False
        )
        .select_related("product")
        .exclude(image="")
    ):
        photos.setdefault(image.product.pk, image)
    return [
        Namesake(variant=variant, image=photos[variant.product.pk])
        for variant in variants
        if variant.product.pk in photos and is_sellable(quantities[variant.pk])
    ]


def list_rooms(
    *, product: Product, traits: PieceTraits | None = None
) -> list[Collection]:
    """Return the first ROOM_LIMIT rooms that a listed piece belongs to.

    Args:
        traits: The answer of get_piece_traits, when the caller has it already.
    """
    rooms = (
        list_open_collections()
        .filter(group__slug=ROOMS_GROUP)
        .select_related(None)
        .select_related("opens_category", "opens_collection")
        .prefetch_related("lines__categories", "lines__values")
    )
    if rooms and traits is None:
        traits = get_piece_traits(product=product)
    if traits is None:
        return []
    held = [room for room in rooms if holds_piece(collection=room, traits=traits)]
    return held[:ROOM_LIMIT]


def _list_facts(
    *,
    detail: ProductDetail,
    pages: dict[int, Collection],
    traits: PieceTraits | None,
) -> list[Fact]:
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
    rooms = list_rooms(product=detail.product, traits=traits)
    if rooms:
        values = [
            FactValue(name=room.short_name or room.name, url=get_page_url(page=room))
            for room in rooms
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


def _list_close(*, detail: ProductDetail, shown: Sequence[Product]) -> list[Product]:
    """Return the pieces in stock that come nearest to a sold-out one.

    The same family in another size comes first, then the same subject in the same
    material, the same subject, and the same category. Among equals the pieces that suit
    the same place outdoors lead, then those within ALIKE_SIZE_RATIO of its size, then
    the nearest price. A piece that shares no family, subject or category is not close.
    Beyond SAME_PIECE_PRICE_RATIO times the price, up or down, a family does not count.
    """
    product = detail.product
    price = _get_price(detail=detail)
    is_same_family = _is_same_family(product=product) & Q(
        min_price__range=(
            price / SAME_PIECE_PRICE_RATIO,
            price * SAME_PIECE_PRICE_RATIO,
        ),
    )
    is_beside = Q(category_id=product.category_id)
    showing = ProductAttributeValue.objects.filter(value__in=_subjects(detail=detail))
    return list(
        _rank(detail=detail)
        .exclude(pk__in=[product.pk for product in shown])
        .filter(is_same_family | is_beside | Q(pk__in=showing.values("product")))
        .annotate(
            is_same_family=is_same_family,
            is_same_kind=Q(shared_subjects__gt=0, is_same_material=True),
            is_beside=is_beside,
            is_same_place=Exists(
                ProductAttributeValue.objects.filter(
                    product=OuterRef("pk"),
                    value__in=_values_of(detail=detail, slug=OUTDOORS_KEY),
                )
            ),
            is_alike_in_size=_is_alike_in_size(detail=detail),
        )
        .order_by(
            "-is_same_family",
            "-is_same_kind",
            "-shared_subjects",
            "-is_beside",
            "-is_same_place",
            "-is_alike_in_size",
            "-is_same_material",
            "price_gap",
            "pk",
        )[:SIMILAR_LIMIT]
    )


def _is_same_family(*, product: Product) -> Q:
    """Return whether a product has the family or the name of a piece."""
    is_same_name = Q(name__iexact=product.name)
    if not product.family:
        return is_same_name
    return is_same_name | Q(family__iexact=product.family)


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


def _is_alike_in_size(*, detail: ProductDetail) -> Q | Value:
    """Return whether the longest side of a listed product is near that of a piece."""
    variant = detail.variant
    sides = (
        [variant.height_mm, variant.width_mm, variant.depth_mm]
        if variant is not None
        else []
    )
    longest = max((side for side in sides if side), default=None)
    if longest is None:
        return Value(False)
    return Q(size_mm__range=(longest / ALIKE_SIZE_RATIO, longest * ALIKE_SIZE_RATIO))


def _subjects(*, detail: ProductDetail) -> list[AttributeValue]:
    """Return the values of the subject of a piece."""
    return _values_of(detail=detail, slug=SUBJECT_KEY)


def _values_of(*, detail: ProductDetail, slug: str) -> list[AttributeValue]:
    """Return the values that a piece holds of one filter."""
    return [
        value
        for row in detail.attributes
        if row.attribute.slug == slug
        for value in row.values
    ]
