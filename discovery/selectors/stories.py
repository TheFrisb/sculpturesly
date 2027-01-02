import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from functools import reduce
from operator import or_
from typing import Any

from django.db.models import (
    Count,
    Exists,
    Min,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    prefetch_related_objects,
)

from catalog.models import (
    Category,
    Collection,
    Product,
    ProductImage,
    ProductVariant,
)
from catalog.selectors import (
    FEATURED,
    get_category_branch_ids,
    list_products,
    prefetch_materials,
)
from content.documents import Mentions, PageKey
from content.models import PieceCutout, Post, PostPage, PostPhoto
from content.prose import first_sentences, to_plain
from content.selectors import (
    HEAVY_FIELDS,
    get_shown_piece_id,
    list_posts,
    public_condition,
)
from discovery.selectors.pages import (
    Photo,
    PieceTraits,
    get_collection_condition,
    get_page_photo,
    get_page_url,
    get_piece_traits,
    get_product_photos,
    holds_piece,
    list_page_products,
)
from suppliers.selectors import annotate_sold_out

PAGE_STORIES = 3
PIECE_STORIES = 3
SUBJECT_LINKS = 5
CROWD_SIZE = 6
CROWD_CHOICE = 3
LINE_LETTERS = 84

type ShopPage = Category | Collection


class PieceState(StrEnum):
    """Whether a piece that a story names can still be bought."""

    IN_STOCK = "in_stock"
    SOLD_OUT = "sold_out"
    GONE = "gone"


@dataclass(frozen=True, slots=True)
class StoryPage:
    """A page in the shop that a story names, while visitors can open it.

    key is what the story calls it by, and page holds its pieces. url opens it: for a
    page that has no address of its own this is the page that opens in its place.
    """

    key: PageKey
    page: ShopPage
    name: str
    url: str
    stock_count: int


@dataclass(frozen=True, slots=True)
class StoryPiece:
    """A piece that a story names.

    product is a list_products row, or a bare one with its images when the piece is
    GONE: then the story keeps its name and its photo, without a link.
    """

    product: Product
    state: PieceState


@dataclass(frozen=True, slots=True)
class PieceRow:
    """The pieces of a row, as its rule or the writer chose them.

    total is how many pieces in stock fit the rule, or were picked and can be shown.
    page is the page in the shop that the row is filled from, or None.
    """

    pieces: list[StoryPiece]
    total: int
    page: StoryPage | None


@dataclass(frozen=True, slots=True)
class StoryParts:
    """Everything that a story names, loaded, for drawing it.

    stories holds only those that readers can open, and photos none of an adult piece.
    """

    pages: dict[PageKey, StoryPage] = field(default_factory=dict)
    pieces: dict[int, StoryPiece] = field(default_factory=dict)
    photos: dict[int, PostPhoto] = field(default_factory=dict)
    stories: dict[int, Post] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PieceStory:
    """A story on the page of a piece, beside the fact that it explains.

    question is what the link says, as a buyer would ask it.
    """

    post: Post
    fact: str
    question: str


@dataclass(frozen=True, slots=True)
class Subject:
    """An entry of the index of the Journal: a page in the shop and its stories."""

    page: StoryPage
    stories: list[Post]


@dataclass(frozen=True, slots=True)
class CrowdPage:
    """A page in the shop as it stands under a list of stories.

    cutout is one of its pieces without the ground of the photo; photo is shown instead
    while there is none, and may be None too.
    """

    page: StoryPage
    cutout: PieceCutout | None
    photo: Photo | None


@dataclass(frozen=True, slots=True)
class StoryCard:
    """A story as a list shows it.

    line is as much of its answer as a list has room for, in whole sentences. Beside
    the title stands its piece, as cutout or without a clean one as piece_photo, or its
    own photo. A story with neither, or with an adult piece, shows its title alone.
    """

    post: Post
    line: str
    cutout: PieceCutout | None = None
    piece_photo: ProductImage | None = None
    photo: PostPhoto | None = None

    @property
    def kind(self) -> str:
        """Return what stands beside the title: piece, photo or words."""
        if self.cutout is not None:
            return "piece"
        if self.piece_photo is not None or self.photo is not None:
            return "photo"
        return "words"


@dataclass(frozen=True, slots=True)
class Targets:
    """What the words of a search can be linked to, with how many there are of each.

    hidden is the name of a piece that the words name exactly and that the lists of the
    shop leave out, so that no story can link to it.
    """

    pages: list[StoryPage]
    pieces: list[StoryPiece]
    stories: list[Post]
    page_count: int
    piece_count: int
    story_count: int
    hidden: str = ""


def get_story_parts(*, mentions: Mentions) -> StoryParts:
    """Load everything that a story names, with a few queries for all of it."""
    return StoryParts(
        pages=get_story_pages(
            keys=[
                *mentions.pages,
                *(
                    (row["page"], row["page_id"])
                    for row in mentions.rows
                    if row["page_id"]
                ),
            ]
        ),
        pieces=get_story_pieces(ids=mentions.pieces),
        photos={
            pk: photo
            for pk, photo in get_story_photos(ids=mentions.photos).items()
            if photo.product is None or not photo.product.is_adult
        },
        stories={
            post.pk: post for post in list_posts().filter(pk__in=mentions.stories)
        },
    )


def get_story_photos(*, ids: Iterable[int]) -> dict[int, PostPhoto]:
    """Return the photos behind the ids, each with its piece as a story shows it."""
    photos = PostPhoto.objects.in_bulk(list(ids))
    shown = {photo.product_id for photo in photos.values() if photo.product_id}
    pieces = get_story_pieces(ids=shown)
    for photo in photos.values():
        if photo.product_id in pieces:
            photo.product = pieces[photo.product_id].product
    return photos


def get_story_pages(*, keys: Iterable[PageKey]) -> dict[PageKey, StoryPage]:
    """Return the pages in the shop behind the keys, those that visitors can open."""
    ids: dict[str, list[int]] = {"category": [], "collection": []}
    for kind, pk in keys:
        ids[kind].append(pk)
    pages: list[tuple[PageKey, ShopPage]] = [
        (("category", page.pk), page)
        for page in Category.objects.filter(pk__in=ids["category"], is_active=True)
    ]
    pages += [
        (("collection", page.pk), page)
        for page in Collection.objects.filter(
            pk__in=ids["collection"], is_published=True
        )
        .select_related("cover", "opens_category", "opens_collection", "group")
        .prefetch_related("lines")
    ]
    return {key: _story_page(key, page) for key, page in pages}


def get_story_pieces(*, ids: Iterable[int]) -> dict[int, StoryPiece]:
    """Return the pieces behind the ids, by id. An adult piece is left out."""
    ids = set(ids)
    if not ids:
        return {}
    listed = annotate_sold_out(products=list_products().filter(pk__in=ids))
    found = {product.pk: _story_piece(product) for product in listed}
    gone = Product.objects.filter(
        pk__in=ids - set(found), is_adult=False
    ).prefetch_related("images", prefetch_materials())
    return found | {
        product.pk: StoryPiece(product=product, state=PieceState.GONE)
        for product in gone
    }


def get_piece_row(
    *, attrs: Mapping[str, Any], parts: StoryParts, shown: Iterable[int] = ()
) -> PieceRow:
    """Return the pieces of a row in a story.

    Pieces that the writer picked keep their order, the sold-out ones too; one that the
    shop no longer sells is left out. A rule gives the first pieces in stock that fit
    it.

    Args:
        attrs: The values of the row, as content.documents.get_attrs returns them.
        parts: What the story names, loaded.
        shown: Ids of pieces that a rule leaves out, because the story shows them.
    """
    key = (attrs["page"], attrs["page_id"])
    page = parts.pages.get(key) if attrs["page_id"] else None
    if attrs["ids"]:
        picked = [parts.pieces[pk] for pk in attrs["ids"] if pk in parts.pieces]
        pieces = [piece for piece in picked if piece.state != PieceState.GONE]
        return PieceRow(pieces=pieces, total=len(pieces), page=page)
    if page is None:
        return PieceRow(pieces=[], total=0, page=None)
    products = list_row_products(attrs=attrs, page=page.page)
    fitting = list(products.values_list("pk", flat=True))
    left_out = set(shown)
    ids = [pk for pk in fitting if pk not in left_out][: attrs["count"]]
    pieces = get_story_pieces(ids=ids)
    return PieceRow(
        pieces=[pieces[pk] for pk in ids if pk in pieces],
        total=len(fitting),
        page=page,
    )


def list_row_products(*, attrs: Mapping[str, Any], page: ShopPage) -> QuerySet[Product]:
    """Return the pieces in stock that fit the rule of a row, featured ones first."""
    products = annotate_sold_out(products=list_page_products(page=page)).filter(
        is_sold_out=False
    )
    if attrs["material"]:
        products = products.filter(attribute_values=attrs["material"])
    if attrs["price"]:
        products = products.filter(min_price__lte=attrs["price"])
    if attrs["height"]:
        low_enough = ProductVariant.objects.filter(
            product=OuterRef("pk"), height_mm__lte=attrs["height"] * 10
        )
        products = products.filter(Exists(low_enough))
    return products.order_by(*FEATURED)


def get_lowest_price(*, page: ShopPage) -> Decimal | None:
    """Return the price of the cheapest piece in stock on a page, or None."""
    products = annotate_sold_out(products=list_page_products(page=page))
    in_stock = products.filter(is_sold_out=False).order_by()
    return in_stock.aggregate(lowest=Min("min_price"))["lowest"]


def count_reach(*, keys: Iterable[PageKey], pieces: Iterable[int] = ()) -> int:
    """Return how many listed pieces a story is true for.

    One query counts them, however many pages there are.

    Args:
        keys: The pages in the shop whose pieces all count.
        pieces: The ids of single pieces that count as well.
    """
    pages = [page.page for page in get_story_pages(keys=keys).values()]
    categories = [page.pk for page in pages if isinstance(page, Category)]
    collections = [page for page in pages if isinstance(page, Collection)]
    prefetch_related_objects(collections, "lines__values", "lines__categories")
    in_collections = reduce(
        or_,
        (get_collection_condition(collection=page) for page in collections),
        Q(pk__in=[]),
    )
    branch = get_category_branch_ids(category_ids=categories)
    held = annotate_sold_out(products=list_products()).filter(
        Q(category__in=branch)
        | Q(in_collections, is_out_of_collections=False)
        | Q(pk__in=list(pieces))
    )
    return held.order_by().count()


def list_page_stories(*, page: ShopPage, limit: int = PAGE_STORIES) -> list[Post]:
    """Return the public stories about a page in the shop.

    First come those that name it before other pages, then the newest.
    """
    kind = "category" if isinstance(page, Category) else "collection"
    rows = PostPage.objects.filter(
        Q(**{kind: page}) | Q(**{f"collection__opens_{kind}": page}),
        post=OuterRef("pk"),
    ).order_by("sortable_order")
    return list(
        list_posts()
        .annotate(place=Subquery(rows.values("sortable_order")[:1]))
        .filter(place__isnull=False)
        .order_by("place", "-published_at", "-pk")[:limit]
    )


def list_next_stories(
    *, post: Post, keys: Iterable[PageKey], limit: int = PAGE_STORIES
) -> list[Post]:
    """Return the public stories to read after one, the closest in subject first.

    Those about the same pages in the shop lead, then those of its topic, then the
    newest of the rest.

    Args:
        keys: The pages in the shop that post is about.
    """
    ids: dict[str, list[int]] = {"category": [], "collection": []}
    for kind, pk in keys:
        ids[kind].append(pk)
    is_shared = Q(pages__category__in=ids["category"]) | Q(
        pages__collection__in=ids["collection"]
    )
    return list(
        list_posts()
        .exclude(pk=post.pk)
        .annotate(
            shared=Count("pages", filter=is_shared, distinct=True),
            is_same_topic=Q(topic=post.topic_id),
        )
        .order_by("-shared", "-is_same_topic", "-published_at", "-pk")[:limit]
    )


def list_piece_stories(
    *, product: Product, traits: PieceTraits | None = None
) -> list[PieceStory]:
    """Return the stories for the page of a piece, at most one beside each fact.

    A story belongs there when it names the piece, or when it is true for the pieces of
    a page in the shop that holds this one. One that names the piece comes first, then
    the newest.

    Args:
        traits: The answer of get_piece_traits, when the caller has it already.
    """
    naming = Post.products.through.objects.filter(post=OuterRef("pk"), product=product)
    asked = list(
        Post.objects.filter(public_condition())
        .exclude(fact="")
        .exclude(question="")
        .annotate(is_named=Exists(naming))
        .order_by("-is_named", "-published_at", "-pk")
        .values_list("pk", "fact", "is_named")
    )
    if not asked:
        return []
    ids = [pk for pk, _, _ in asked]
    true_for = _list_ids_true_for(product=product, post_ids=ids, traits=traits)
    chosen: dict[str, int] = {}
    for pk, fact, is_named in asked:
        if is_named or pk in true_for:
            chosen.setdefault(fact, pk)
    shown = list(chosen.items())[:PIECE_STORIES]
    posts = list_posts().in_bulk([pk for _, pk in shown])
    return [
        PieceStory(post=posts[pk], fact=fact, question=posts[pk].question)
        for fact, pk in shown
        if pk in posts
    ]


def list_subjects() -> list[Subject]:
    """Return the index of the Journal: each story under its main page in the shop.

    A story stands under the first of its pages that visitors can open, because its
    short name is written for that one. The entries stand in the order of the alphabet,
    each with its newest stories.
    """
    rows = (
        PostPage.objects.filter(
            post__in=Post.objects.filter(public_condition()).values("pk")
        )
        .select_related("post")
        .defer(*(f"post__{name}" for name in HEAVY_FIELDS))
        .order_by("-post__published_at", "-post", "sortable_order", "pk")
    )
    keys = {_row_key(row) for row in rows}
    pages = get_story_pages(keys=keys)
    found: dict[str, Subject] = {}
    placed: set[int] = set()
    for row in rows:
        page = pages.get(_row_key(row))
        if page is None or row.post_id in placed:
            continue
        placed.add(row.post_id)
        subject = found.setdefault(page.url, Subject(page=page, stories=[]))
        if len(subject.stories) < SUBJECT_LINKS:
            subject.stories.append(row.post)
    return sorted(found.values(), key=lambda subject: subject.page.name.casefold())


def list_story_cards(*, posts: Iterable[Post]) -> list[StoryCard]:
    """Return stories as a list shows them, in the order given.

    Args:
        posts: Rows with their photo loaded, such as those of list_posts.
    """
    posts = list(posts)
    named = {post.pk: get_shown_piece_id(post=post) for post in posts}
    adult = set(
        Product.objects.filter(
            pk__in={pk for pk in named.values() if pk}, is_adult=True
        ).values_list("pk", flat=True)
    )
    beside = {
        post.pk: pk
        for post in posts
        if post.opening == Post.Opening.PIECE
        and (pk := named[post.pk]) is not None
        and pk not in adult
    }
    cutouts = {
        (row.product_id, row.cut): row
        for row in PieceCutout.objects.filter(
            product__in=set(beside.values()), is_rough=False
        )
    }
    photos = get_product_photos(
        product_ids={
            beside[post.pk]
            for post in posts
            if post.pk in beside and (beside[post.pk], post.cut) not in cutouts
        }
    )
    return [
        StoryCard(
            post=post,
            line=first_sentences(to_plain(post.standfirst), limit=LINE_LETTERS),
            cutout=cutouts.get((beside.get(post.pk, 0), post.cut)),
            piece_photo=photos.get(beside.get(post.pk, 0)),
            photo=post.photo
            if post.opening == Post.Opening.PHOTO and named[post.pk] not in adult
            else None,
        )
        for post in posts
    ]


def list_page_keys(*, posts: Iterable[Post]) -> list[PageKey]:
    """Return what the public texts of stories call the pages that they are about.

    The pages that come first in a story, and in an earlier one of posts, lead.
    """
    order = {post.pk: place for place, post in enumerate(posts)}
    rows = sorted(
        PostPage.objects.filter(post__in=order),
        key=lambda row: (row.sortable_order, order[row.post_id]),
    )
    return [_row_key(row) for row in rows]


def list_stocked_pages(*, keys: Sequence[PageKey]) -> list[StoryPage]:
    """Return the pages in the shop behind the keys that have pieces in stock.

    They keep their order, and none stands there twice.
    """
    pages = get_story_pages(keys=keys)
    listed: dict[str, StoryPage] = {}
    for key in keys:
        page = pages.get(key)
        if page is not None and page.stock_count:
            listed.setdefault(page.url, page)
    return list(listed.values())


def list_crowd(
    *,
    keys: Sequence[PageKey],
    stocked: Sequence[StoryPage] | None = None,
    more: Iterable[Post] = (),
    limit: int = CROWD_SIZE,
) -> list[CrowdPage]:
    """Return the pages in the shop that stories are about, for the end of a page.

    Each stands there as one of its pieces, cut out, and no piece twice. A page that
    has none yet shows the photo of a piece instead.

    Args:
        keys: The pages, as list_page_keys returns them.
        stocked: The answer of list_stocked_pages for keys; None to read it here.
        more: Stories whose pages fill the places that keys leave empty.
    """
    if stocked is None:
        stocked = list_stocked_pages(keys=keys)
    listed = {page.url: page for page in stocked}
    if len(listed) < limit:
        for page in list_stocked_pages(keys=list_page_keys(posts=more)):
            listed.setdefault(page.url, page)
    pages = list(listed.values())[:limit]
    prefetch_related_objects(
        [page.page for page in pages if isinstance(page.page, Collection)],
        "lines__values",
        "lines__categories",
    )
    covers = [page.page.cover.product_id for page in pages if page.page.cover]
    clean = PieceCutout.objects.filter(
        cut=Post.Cut.USUAL, is_rough=False, product__is_adult=False
    )
    by_piece = {row.product_id: row for row in clean.filter(product__in=covers)}
    used: set[int] = set()
    crowd = []
    for page in pages:
        cover = page.page.cover.product_id if page.page.cover else None
        cutout = by_piece.get(cover) if cover not in used else None
        if cutout is None:
            choice = list_crowd_pieces(page=page.page).exclude(pk__in=used)
            choice = choice.filter(pk__in=clean.values("product"))
            piece = choice.values_list("pk", flat=True).first()
            cutout = clean.filter(product=piece).first() if piece else None
        if cutout is not None:
            used.add(cutout.product_id)
        photo = None if cutout else get_page_photo(page=page.page)
        crowd.append(CrowdPage(page=page, cutout=cutout, photo=photo))
    return crowd


def list_crowd_pieces(*, page: ShopPage) -> QuerySet[Product]:
    """Return the pieces of a page that can stand for it: in stock, featured first."""
    products = annotate_sold_out(products=list_page_products(page=page))
    return products.filter(is_sold_out=False).order_by(*FEATURED)


def find_targets(
    *, query: str, kinds: Iterable[str], limit: int = 8, without: int | None = None
) -> Targets:
    """Find what a story can link to by the words of its name, or a piece by its SKU.

    Args:
        kinds: Any of "page", "piece" and "story".
        limit: How many of each to return; the counts are of all.
        without: The id of the story that asks, which is no target for itself.
    """
    words = query.split()
    kinds = set(kinds)
    pages = _find_pages(words) if "page" in kinds and words else []
    pieces = annotate_sold_out(products=list_products())
    if "piece" in kinds and words:
        pieces = pieces.filter(pk__in=_find_piece_ids(query, words))
    else:
        pieces = pieces.none()
    stories = Post.objects.none()
    if "story" in kinds and words:
        stories = Post.objects.filter(
            _holds("title", words), deleted_at__isnull=True
        ).exclude(Q(title="") | Q(pk=without))
    piece_count = pieces.count()
    hidden = None
    if "piece" in kinds and words and not piece_count:
        hidden = Product.objects.filter(_find_condition(query, words)).first()
    return Targets(
        pages=pages[:limit],
        pieces=[
            _story_piece(product)
            for product in pieces.order_by("is_sold_out", *FEATURED)[:limit]
        ],
        stories=list(stories.order_by("-pk")[:limit]),
        page_count=len(pages),
        piece_count=piece_count,
        story_count=stories.count(),
        hidden=hidden.name if hidden else "",
    )


def _story_page(key: PageKey, page: ShopPage) -> StoryPage:
    return StoryPage(
        key=key,
        page=page,
        name=page.name,
        url=get_page_url(page=page),
        stock_count=page.stock_count,
    )


def _story_piece(product: Any) -> StoryPiece:
    state = PieceState.SOLD_OUT if product.is_sold_out else PieceState.IN_STOCK
    return StoryPiece(product=product, state=state)


def _row_key(row: PostPage) -> PageKey:
    if row.category_id is not None:
        return "category", row.category_id
    return "collection", row.collection_id or 0


def _list_ids_true_for(
    *, product: Product, post_ids: Iterable[int], traits: PieceTraits | None
) -> set[int]:
    """Return the ids of the stories that hold for the pieces of a page with this one.

    The piece is read once and held against every page, and every page is read once, so
    that more stories and more pages add no queries.
    """
    rows = PostPage.objects.filter(post__in=post_ids, is_on_pieces=True)
    named = list(rows.values_list("post", "category", "collection"))
    if named and traits is None:
        traits = get_piece_traits(product=product)
    if not named or traits is None:
        return set()
    collections = Collection.objects.filter(pk__in={pk for _, _, pk in named if pk})
    holding = {
        collection.pk
        for collection in collections.prefetch_related(
            "lines__categories", "lines__values"
        )
        if holds_piece(collection=collection, traits=traits)
    }
    return {
        post
        for post, category, collection in named
        if category in traits.category_ids or collection in holding
    }


def _find_pages(words: list[str]) -> list[StoryPage]:
    """Return the pages whose name holds every word, the fullest first."""
    categories = Category.objects.filter(
        _holds("name", words), is_active=True, stock_count__gt=0
    )
    collections = Collection.objects.filter(
        _holds("name", words), is_published=True, stock_count__gt=0
    )
    keys: list[PageKey] = [
        *(("collection", pk) for pk in collections.values_list("pk", flat=True)),
        *(("category", pk) for pk in categories.values_list("pk", flat=True)),
    ]
    pages = get_story_pages(keys=keys)
    by_url: dict[str, StoryPage] = {}
    for page in pages.values():
        by_url.setdefault(page.url, page)
    typed = " ".join(words).casefold()
    return sorted(
        by_url.values(),
        key=lambda page: (
            not page.name.casefold().startswith(typed),
            -page.stock_count,
        ),
    )


def _find_condition(query: str, words: list[str]) -> Q:
    skus = ProductVariant.objects.filter(sku__istartswith=query.strip())
    return _holds("name", words) | Q(pk__in=skus.values("product"))


def _find_piece_ids(query: str, words: list[str]) -> QuerySet[Any]:
    return Product.objects.filter(_find_condition(query, words)).values("pk")


def _holds(name: str, words: Iterable[str]) -> Q:
    """Return the condition that words of a field begin with each of the words.

    Their order does not matter. "owl" finds an owl and no bowl.
    """
    return Q(*(Q(**{f"{name}__iregex": _begin(word)}) for word in words))


def _begin(word: str) -> str:
    """Return the pattern with which PostgreSQL finds words that begin like this one."""
    return (r"\m" if word[0].isalnum() else "") + re.escape(word)
