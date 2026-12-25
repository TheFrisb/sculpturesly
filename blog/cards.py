"""What the writing screen shows of a piece, a page in the shop, a story or a photo."""

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from django.db.models import prefetch_related_objects
from django.urls import reverse

from blog.credits import read_credit
from blog.ledges import get_cutout_aspect
from catalog.models import (
    Category,
    Collection,
    Product,
    ProductImage,
    ProductVariant,
)
from catalog.selectors import prefetch_materials
from catalog.templatetags.pieces import centimetres, names, price, specs
from common.images import get_size
from content.days import read_clock
from content.documents import PAGE_KINDS, PageKey, get_mentions
from content.models import PieceCutout, Post, PostPhoto
from content.selectors import (
    HEAVY_FIELDS,
    UNTITLED,
    is_public,
    is_scheduled,
    list_cutouts,
    read_ai_mark,
)
from discovery.selectors import (
    PieceState,
    StoryPage,
    StoryPiece,
    get_story_pages,
    get_story_pieces,
    list_story_cards,
)

SMALL_COPY = 400
PHOTO_COPY = 1000
GONE = "gone"
STATES = {
    PieceState.IN_STOCK: "",
    PieceState.SOLD_OUT: "sold_out",
    PieceState.GONE: GONE,
}
PAGE_MODELS = {"category": Category, "collection": Collection}

type Card = dict[str, Any]
type Size = tuple[int, int]


def get_named_cards(*, data: Mapping[str, Any]) -> dict[str, Card]:
    """Return a card for everything that a working copy names, by kind and id.

    What a photo shows has a card as well. What no longer exists has one without a
    name; only a photo that is gone has none.
    """
    mentions = get_mentions(document=data["body"])
    photo_ids = mentions.photos | {data["photo"]} - {None}
    photos = PostPhoto.objects.in_bulk(list(photo_ids))
    shown = {photo.product_id for photo in photos.values() if photo.product_id}
    piece_ids = mentions.pieces | shown | {data["piece"]} - {None}
    pages = mentions.pages | {(row["kind"], row["id"]) for row in data["pages"]}
    pieces = get_story_pieces(ids=piece_ids)
    _set_pieces(photos.values(), pieces)
    cards = [
        *make_photo_cards(photos=photos.values()),
        *make_piece_cards(pieces=[*pieces.values(), *_find_hidden(piece_ids, pieces)]),
        *_get_page_cards({key for key in pages if key[1]}),
        *make_story_cards(posts=_list_posts(mentions.stories)),
    ]
    found = {f"{card['kind']}:{card['id']}": card for card in cards}
    named = [
        *(("piece", pk) for pk in piece_ids),
        *(key for key in pages if key[1]),
        *(("story", pk) for pk in mentions.stories),
    ]
    missing = {
        f"{kind}:{pk}": _make_card(kind, pk, state=GONE)
        for kind, pk in named
        if f"{kind}:{pk}" not in found
    }
    return found | missing


def make_piece_cards(*, pieces: Iterable[StoryPiece], sku: str = "") -> list[Card]:
    """Return the cards of pieces, in the order given.

    Args:
        sku: What was typed in a search. A piece is named by the variant whose SKU
            begins with it, and by its default variant otherwise.
    """
    pieces = list(pieces)
    ids = [piece.product.pk for piece in pieces]
    cutouts = list_cutouts(product_ids=ids)
    skus = _read_skus(ids, sku)
    return [
        _make_piece_card(
            piece, skus.get(piece.product.pk, ""), cutouts.get(piece.product.pk)
        )
        for piece in pieces
    ]


def make_page_cards(*, pages: Iterable[StoryPage]) -> list[Card]:
    """Return the cards of pages in the shop, in the order given."""
    pages = list(pages)
    covers = ProductImage.objects.in_bulk(
        [page.page.cover_id for page in pages if page.page.cover_id]
    )
    return [
        _make_card(
            *page.key,
            name=page.name,
            line=f"{page.stock_count} in stock",
            url=page.url,
            image=_shrink_page_photo(page.page, covers.get(page.page.cover_id)),
            count=page.stock_count,
        )
        for page in pages
    ]


def make_story_cards(*, posts: Iterable[Post]) -> list[Card]:
    """Return the cards of stories, in the order given."""
    posts = list(posts)
    prefetch_related_objects(posts, "photo")
    shown = zip(posts, list_story_cards(posts=posts), strict=True)
    return [
        _make_card(
            "story",
            post.pk,
            name=post.title or UNTITLED,
            line=_describe_story(post),
            state=_read_state(post),
            url=reverse("blog:post", args=[post.slug]) if is_public(post=post) else "",
            image=_shrink_story_picture(card.cutout, card.piece_photo, card.photo),
            published_at=post.published_at,
        )
        for post, card in shown
    ]


def make_photo_cards(*, photos: Iterable[PostPhoto]) -> list[Card]:
    """Return the cards of photos, in the order given.

    Args:
        photos: Each best with its product as get_story_photos gives it, so that the
            credit names the material and the size of the piece.
    """
    return [_make_photo_card(photo) for photo in photos]


def make_cutout(*, cutout: PieceCutout) -> Card:
    """Return a piece without its ground, as the writing screen draws it."""
    return {
        "image": {
            "src": cutout.image.url,
            "width": cutout.width,
            "height": cutout.height,
        },
        "small": cutout.small.url,
        "outline": cutout.outline.url,
        "aspect": get_cutout_aspect(cutout=cutout),
        "top_share": cutout.top_share,
        "is_rough": cutout.is_rough,
    }


def shrink(*, photo: ProductImage) -> Card:
    """Return the small copy of a photo of a piece, with its size."""
    return _shrink(photo.picture.thumbnail, get_size(name=str(photo.image.name)))


def write_day(moment: datetime) -> str:
    """Return the day of a moment as readers see it, such as 8 February 2027."""
    day = read_clock(moment=moment)
    return f"{day.day} {day:%B %Y}"


def _make_card(kind: str, pk: int, **values: Any) -> Card:
    empty = {"name": "", "line": "", "state": "", "url": "", "image": None}
    return {"kind": kind, "id": pk, **empty, "count": None, **values}


def _make_piece_card(piece: StoryPiece, sku: str, cutout: PieceCutout | None) -> Card:
    product: Any = piece.product
    is_listed = piece.state != PieceState.GONE
    material = names(getattr(product, "materials", []))
    facts = specs(product, ", ") if is_listed else material
    amount = price(product)
    words = ", ".join(part for part in (facts, amount) if part)
    photo = next(iter(product.images.all()), None)
    return _make_card(
        "piece",
        product.pk,
        name=product.name,
        line=" · ".join(part for part in (sku, words) if part),
        state=STATES[piece.state],
        url=reverse("shop:product", args=[product.slug]) if is_listed else "",
        image=shrink(photo=photo) if photo else None,
        sku=sku,
        material=material,
        height=centimetres(getattr(product, "size_mm", None)),
        price=amount,
        facts=facts,
        cutout=make_cutout(cutout=cutout) if cutout else None,
    )


def _make_photo_card(photo: PostPhoto) -> Card:
    return {
        "kind": "photo",
        "id": photo.pk,
        "name": photo.name,
        "width": photo.width,
        "height": photo.height,
        "image": _shrink_photo(photo),
        "alt": photo.alt,
        "origin": photo.origin,
        "product": photo.product_id,
        "product_name": photo.product.name if photo.product else "",
        "maker": photo.maker,
        "title": photo.title,
        "year": photo.year,
        "holder": photo.holder,
        "address": photo.address,
        "licence": photo.licence,
        "licence_read_on": photo.licence_read_on,
        "is_changed": photo.is_changed,
        "focus_x": photo.focus_x,
        "focus_y": photo.focus_y,
        "is_on_white": photo.is_on_white,
        "is_ready": photo.is_ready,
        "credit": str(read_credit(photo=photo)),
        "mark": read_ai_mark(photo=photo),
    }


def _read_skus(ids: list[int], typed: str) -> dict[int, str]:
    """Return the SKU that names each piece, by product id."""
    rows = ProductVariant.objects.filter(product__in=ids).order_by(
        "product", "-is_default", "sortable_order", "pk"
    )
    start = typed.casefold()
    found: dict[int, str] = {}
    for pk, sku in rows.values_list("product", "sku"):
        is_meant = bool(start) and sku.casefold().startswith(start)
        if pk not in found or (is_meant and not _begins(found[pk], start)):
            found[pk] = sku
    return found


def _begins(sku: str, start: str) -> bool:
    return sku.casefold().startswith(start)


def _find_hidden(
    ids: Iterable[int], found: Mapping[int, StoryPiece]
) -> list[StoryPiece]:
    """Return the pieces that the lists of the shop leave out, as no longer there."""
    missing = [pk for pk in ids if pk not in found]
    if not missing:
        return []
    products = Product.objects.filter(pk__in=missing)
    return [
        StoryPiece(product=product, state=PieceState.GONE)
        for product in products.prefetch_related("images", prefetch_materials())
    ]


def _get_page_cards(keys: set[PageKey]) -> list[Card]:
    """Return the cards of pages in the shop, also of those that were closed."""
    pages = get_story_pages(keys=keys)
    closed = []
    for kind in PAGE_KINDS:
        ids = [pk for name, pk in keys - set(pages) if name == kind]
        rows = PAGE_MODELS[kind].objects.in_bulk(ids) if ids else {}
        closed += [
            _make_card(kind, pk, name=page.name, state="closed", count=0)
            for pk, page in rows.items()
        ]
    return [*make_page_cards(pages=pages.values()), *closed]


def _list_posts(ids: Iterable[int]) -> list[Post]:
    ids = list(ids)
    if not ids:
        return []
    posts = Post.objects.filter(pk__in=ids, deleted_at__isnull=True)
    return list(posts.select_related("photo").defer(*HEAVY_FIELDS))


def _set_pieces(photos: Iterable[PostPhoto], pieces: Mapping[int, StoryPiece]) -> None:
    """Give each photo its piece as a story shows it, without a query for each."""
    for photo in photos:
        piece = pieces.get(photo.product_id or 0)
        if piece is not None:
            photo.product = piece.product


def _read_state(post: Post) -> str:
    return "" if is_public(post=post) else "draft"


def _describe_story(post: Post) -> str:
    if post.published_at is not None and is_public(post=post):
        return f"Public since {write_day(post.published_at)}"
    if post.published_at is not None and is_scheduled(post=post):
        return f"Goes public on {write_day(post.published_at)}"
    return "Draft"


def _shrink_page_photo(
    page: Category | Collection, cover: ProductImage | None
) -> Card | None:
    if page.picture:
        return _shrink(page.picture.thumbnail, get_size(name=str(page.image.name)))
    return shrink(photo=cover) if cover else None


def _shrink_story_picture(
    cutout: PieceCutout | None, piece: ProductImage | None, photo: PostPhoto | None
) -> Card | None:
    if cutout is not None:
        size = (cutout.width, cutout.height)
        return _shrink(cutout.small.url, size)
    if piece is not None:
        return shrink(photo=piece)
    return _shrink_photo(photo) if photo is not None else None


def _shrink_photo(photo: PostPhoto) -> Card:
    """Return the copy of a photo for the text, or its file until that is made."""
    if not photo.is_ready:
        return {
            "src": photo.image.url,
            "width": photo.width,
            "height": photo.height,
        }
    copy = getattr(photo, f"picture_webp_{PHOTO_COPY}")
    return _shrink(copy.url, (photo.width, photo.height), PHOTO_COPY)


def _shrink(src: str, size: Size | None, width: int = SMALL_COPY) -> Card:
    """Return a copy at most width pixels wide, with the size that it has."""
    whole, height = size if size and all(size) else (width, width)
    share = min(1, width / whole)
    return {"src": src, "width": round(whole * share), "height": round(height * share)}
