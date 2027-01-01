from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from django.db.models import OuterRef, Q, Subquery
from django.urls import reverse

from catalog.models import Collection, Product, ProductAttributeValue
from catalog.selectors import FEATURED, KIND_SLUG, list_products
from common.slugs import get_present_slugs
from content.selectors import RoomPhoto, get_room_photos
from discovery.selectors.filters import filter_products
from discovery.selectors.pages import (
    ROOMS_GROUP,
    SUBJECT_KEY,
    SUBJECTS_GROUP,
    PageLink,
    Photo,
    add_filters,
    get_final_page,
    get_group_link,
    get_opened_filters,
    get_page_link,
    get_page_url,
    list_open_collections,
    list_page_products,
)
from discovery.selectors.ranges import (
    CURRENCY_SIGN,
    PRICE_KEY,
    Span,
    get_price_label,
)
from suppliers.selectors import annotate_sold_out

ROOM_KEY = "room"
PRICE_CAPS = (50, 100, 200, 500)
HOME_SUBJECTS = 8
ENOUGH_PIECES = 4
PIECES = 10
PIECES_BESIDE_PHOTO = 6


@dataclass(frozen=True, slots=True)
class PickerChoice:
    """A room or a subject of the picker.

    link leads to its page, and url to the home page with it picked, under the price
    limit of the pick on show.
    """

    slug: str
    link: PageLink
    url: str
    is_picked: bool


@dataclass(frozen=True, slots=True)
class PickerLimit:
    """A highest price for the pieces of a pick, or any price with cap None.

    option is how the filter Price writes it, empty for any price. label stands on its
    button and name says it in full, as in €50 and Up to €50. total counts the pieces in
    stock within it. url leads to the home page with the limit set, and page_url to
    these pieces on the page of the pick.
    """

    cap: int | None
    option: str
    label: str
    name: str
    total: int
    url: str
    page_url: str


@dataclass(frozen=True, slots=True)
class Pick:
    """What the picker shows for a room or a subject.

    photo is that of the room, or None. pieces are in stock and within limit, the
    pictured one first when it is among them, then one of each kind before a second of
    any. wider is the first higher limit with ENOUGH_PIECES, while limit has fewer.
    """

    link: PageLink
    photo: RoomPhoto | None
    limits: list[PickerLimit]
    limit: PickerLimit
    wider: PickerLimit | None
    pieces: list[Product]


@dataclass(frozen=True, slots=True)
class Picker:
    """The picker of the home page: a room or a subject, then a highest price.

    pick is what the visitor asked for while is_asked, or else the first room with its
    pictured piece in stock, which only a wide screen shows. key says which of the two
    lists it is from.
    """

    rooms: list[PickerChoice]
    subjects: list[PickerChoice]
    all_subjects: PageLink | None
    key: str
    pick: Pick
    is_asked: bool


@dataclass(frozen=True, slots=True)
class _Piece:
    """A piece in stock, as the picker counts and mixes it."""

    pk: int
    price: Decimal | None
    kind: int | None

    def is_within(self, cap: int | None) -> bool:
        """Return whether the filter Price keeps the piece under cap."""
        return cap is None or (self.price is not None and 0 < self.price <= cap)


def get_picker(*, room: str = "", subject: str = "", price: str = "") -> Picker | None:
    """Return the picker with a room or a subject picked, or None without any to pick.

    The choices are the open rooms and the first HOME_SUBJECTS open subjects by their
    place on the home page.

    Args:
        room: Slug of a room; one that is not among the choices picks nothing.
        subject: Slug of a subject, which goes before a room.
        price: The highest price as the filter Price writes it, such as "0-200". While
            nothing fits it, the next higher one that a piece fits takes its place.
    """
    pages = list(
        list_open_collections()
        .filter(Q(group__slug=ROOMS_GROUP) | Q(home_order__isnull=False))
        .select_related("group")
    )
    rooms = [page for page in pages if _get_key(page) == ROOM_KEY]
    subjects = sorted(
        (page for page in pages if _get_key(page) == SUBJECT_KEY),
        key=lambda page: page.home_order or 0,
    )[:HOME_SUBJECTS]
    photos = get_room_photos()
    asked = _find(subjects, slug=subject) or _find(rooms, slug=room)
    page = asked or _get_first(rooms=rooms, photos=photos) or next(iter(subjects), None)
    if page is None:
        return None
    pick = _get_pick(page=page, photo=photos.get(page.pk), price=price)
    groups = [row.group for row in subjects if row.group is not None]
    return Picker(
        rooms=[
            PickerChoice(
                slug=row.slug,
                link=_get_link(page=row, photo=photos.get(row.pk)),
                url=_get_home_url(page=row, option=pick.limit.option),
                is_picked=row == page,
            )
            for row in rooms
        ],
        subjects=[
            PickerChoice(
                slug=row.slug,
                link=_get_link(page=row, photo=None),
                url=_get_home_url(page=row, option=pick.limit.option),
                is_picked=row == page,
            )
            for row in subjects
        ],
        all_subjects=get_group_link(
            group=next((row for row in groups if row.slug == SUBJECTS_GROUP), None)
        ),
        key=_get_key(page),
        pick=pick,
        is_asked=asked is not None,
    )


def _get_key(page: Collection) -> str:
    """Return the query parameter that picks a page: that of a room or a subject."""
    is_room = page.group is not None and page.group.slug == ROOMS_GROUP
    return ROOM_KEY if is_room else SUBJECT_KEY


def _find(pages: Iterable[Collection], *, slug: str) -> Collection | None:
    """Return the page that has a slug, or else the one that had it before."""
    found = {page.slug: page for page in pages}
    if slug and slug not in found:
        [slug] = get_present_slugs(model=Collection, slugs=[slug])
    return found.get(slug)


def _get_first(
    *, rooms: Sequence[Collection], photos: Mapping[int, RoomPhoto]
) -> Collection | None:
    """Return the first room whose pictured piece is in stock, or else the first."""
    for page in rooms:
        photo = photos.get(page.pk)
        if photo is not None and not getattr(photo.product, "is_sold_out", True):
            return page
    return next(iter(rooms), None)


def _get_link(*, page: Collection, photo: RoomPhoto | None) -> PageLink:
    """Return the link to a page under its short name, with the photo of its room."""
    link = get_page_link(page=page, name=page.short_name)
    if photo is None or not photo.room.picture:
        return link
    return replace(link, photo=Photo(picture=photo.room.picture, is_styled=True))


def _get_home_url(*, page: Collection, option: str) -> str:
    """Return the address of the home page with page picked under a price limit."""
    filters = {_get_key(page): [page.slug]}
    if option:
        filters[PRICE_KEY] = [option]
    return add_filters(url=reverse("shop:home"), filters=filters)


def _get_pick(*, page: Collection, photo: RoomPhoto | None, price: str) -> Pick:
    """Return the pieces of a page that the picker shows, with its price limits."""
    pieces = _read_pieces(page=page)
    limits = _get_limits(page=page, pieces=pieces)
    asked = next((n for n, row in enumerate(limits) if row.option == price), -1)
    limit = next((row for row in limits[asked:] if row.total), limits[-1])
    wider = None
    if limit.total < ENOUGH_PIECES:
        higher = limits[limits.index(limit) + 1 :]
        wider = next((row for row in higher if row.total >= ENOUGH_PIECES), None)
    pictured = photo.product if photo is not None else None
    fitting = [piece for piece in pieces if piece.is_within(limit.cap)]
    shown = [piece.pk for piece in fitting if pictured and piece.pk == pictured.pk]
    others = _mix([piece for piece in fitting if piece.pk not in shown])
    shown += others[: PIECES if photo is None else PIECES_BESIDE_PHOTO]
    products = {row.pk: row for row in list_products().filter(pk__in=shown)}
    return Pick(
        link=_get_link(page=page, photo=photo),
        photo=photo,
        limits=limits,
        limit=limit,
        wider=wider,
        pieces=[products[pk] for pk in shown if pk in products],
    )


def _read_pieces(*, page: Collection) -> list[_Piece]:
    """Return the pieces of a page that are in stock, in the order of the page."""
    opened = get_final_page(page=page)
    kind = ProductAttributeValue.objects.filter(
        product=OuterRef("pk"), value__attribute__slug=KIND_SLUG
    ).order_by("value_id")
    fitting = filter_products(
        products=list_page_products(page=opened),
        selected=get_opened_filters(page=page),
    )
    rows = (
        annotate_sold_out(products=fitting)
        .filter(is_sold_out=False)
        .annotate(kind_id=Subquery(kind.values("value")[:1]))
    )
    if isinstance(opened, Collection):
        rows = rows.order_by("position", *FEATURED)
    return [
        _Piece(pk=pk, price=price, kind=kind)
        for pk, price, kind in rows.values_list("pk", "min_price", "kind_id")
    ]


def _get_limits(*, page: Collection, pieces: Sequence[_Piece]) -> list[PickerLimit]:
    """Return the price limits from the lowest to any price, with what each leaves."""
    url = get_page_url(page=get_final_page(page=page))
    filters = get_opened_filters(page=page)
    limits = []
    for cap in (*PRICE_CAPS, None):
        option = "" if cap is None else Span(low=0, high=cap).option
        chosen = {PRICE_KEY: [option]} if option else {}
        limits.append(
            PickerLimit(
                cap=cap,
                option=option,
                label="Any" if cap is None else f"{CURRENCY_SIGN}{cap}",
                name="Any price" if cap is None else get_price_label(low=0, high=cap),
                total=sum(piece.is_within(cap) for piece in pieces),
                url=_get_home_url(page=page, option=option),
                page_url=add_filters(url=url, filters=chosen | filters),
            )
        )
    return limits


def _mix(pieces: Iterable[_Piece]) -> list[int]:
    """Return the ids of pieces, one of each kind before a second of any."""
    seen = set()
    first, rest = [], []
    for piece in pieces:
        (rest if piece.kind in seen else first).append(piece.pk)
        seen.add(piece.kind)
    return first + rest
