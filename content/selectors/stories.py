from collections.abc import Iterable
from dataclasses import dataclass

from django.contrib.postgres.search import SearchHeadline, SearchRank
from django.db.models import Exists, F, OuterRef, Q, QuerySet
from django.db.models.functions import Coalesce
from django.utils import timezone

from common.search import SEARCH_CONFIG, search_words, text_query
from content.documents import list_links, walk
from content.models import (
    JournalRedirect,
    PieceCutout,
    Post,
    PostPage,
    PostPhoto,
    SharePicture,
    Topic,
)

MARK_START = "\ue000"
MARK_END = "\ue001"
EXCERPT_MIN_WORDS = 18
EXCERPT_MAX_WORDS = 34
SHOP_LINKS = 2
LARGE_CUTOUT = 1100
SMALL_CUTOUT = 640
HEAVY_FIELDS = ("body", "sources", "body_text", "search_vector")
HEAVY_PIECE_FIELDS = (
    "piece__long_description",
    "piece__search_vector",
    "piece__search_words",
)
AI_MARKS: dict[str, str] = {
    PostPhoto.Origin.GENERATED: "AI generated",
    PostPhoto.Origin.SCENE: "AI modified",
}


@dataclass(frozen=True, slots=True)
class StoryAddress:
    """What stands at an address of the Journal.

    post is the story that lives there. moved_to is the one that the address leads to
    instead, because the story was renamed or replaced. is_gone is True for a story
    that was taken offline without another one in its place.
    """

    post: Post | None = None
    moved_to: Post | None = None
    is_gone: bool = False


def public_condition() -> Q:
    """Return the condition on Post for the stories that readers can see now."""
    return Q(
        published_at__lte=timezone.now(),
        offline_at__isnull=True,
        deleted_at__isnull=True,
    )


def is_public(*, post: Post) -> bool:
    """Return whether readers can see a story now."""
    return (
        post.published_at is not None
        and post.published_at <= timezone.now()
        and post.offline_at is None
        and post.deleted_at is None
    )


def is_scheduled(*, post: Post) -> bool:
    """Return whether a story goes public by itself on a later day."""
    return (
        post.published_at is not None
        and post.published_at > timezone.now()
        and post.offline_at is None
        and post.deleted_at is None
    )


def is_finished(*, post: Post) -> bool:
    """Return whether a story has all that the Journal asks of one.

    That is checked facts, sources, a row of pieces and two links into the shop.
    """
    if not (post.checked_on and list_sources(post=post) and post.body):
        return False
    kinds = [kind for kind, _ in list_links(document=post.body)]
    has_row = any(node["type"] == "pieceRow" for node in walk(post.body))
    return has_row and len(kinds) - kinds.count("story") >= SHOP_LINKS


def has_stories_without_sources() -> bool:
    """Return whether readers can find a story that names no source at its end."""
    posts = Post.objects.filter(public_condition()).only("sources")
    return any(not list_sources(post=post) for post in posts)


def list_sources(*, post: Post) -> list[dict[str, str]]:
    """Return the sources of a story, without the rows in which nobody wrote one."""
    return [
        row
        for row in post.sources
        if any(row.get(name, "").strip() for name in ("who", "title", "address"))
    ]


def read_ai_mark(*, photo: PostPhoto) -> str:
    """Return the label on a photo that was made with AI, or an empty text."""
    return AI_MARKS.get(photo.origin, "")


def get_shown_piece_id(*, post: Post) -> int | None:
    """Return the id of the piece in the picture beside a title, or None.

    That is the piece itself, or the one that the photo of the story shows.
    """
    if post.opening == Post.Opening.PIECE:
        return post.piece_id
    if post.opening == Post.Opening.PHOTO and post.photo is not None:
        return post.photo.product_id
    return None


def list_share_pictures() -> QuerySet[SharePicture]:
    """Return the pictures of stories for other sites, but none of an adult piece."""
    return SharePicture.objects.exclude(
        post__opening=Post.Opening.PIECE, post__piece__is_adult=True
    ).exclude(post__opening=Post.Opening.PHOTO, post__photo__product__is_adult=True)


def list_posts(*, topic: Topic | None = None) -> QuerySet[Post]:
    """Return the public stories, of one topic or of all, for lists.

    Returns:
        An unevaluated queryset, newest first, with the topic, the photo and the piece
        beside the title loaded and the text left unloaded.
    """
    posts = Post.objects.filter(public_condition())
    if topic is not None:
        posts = posts.filter(topic=topic)
    return posts.select_related("topic", "photo", "piece").defer(
        *HEAVY_FIELDS, *HEAVY_PIECE_FIELDS
    )


def list_topics() -> QuerySet[Topic]:
    """Return the topics that have a public story, in the order of the Journal."""
    public = Post.objects.filter(public_condition(), topic=OuterRef("pk"))
    return Topic.objects.filter(Exists(public))


def list_topic_cutouts() -> dict[int, PieceCutout]:
    """Return a piece that can stand for each topic, by topic id, and none twice.

    That is the one of its newest story that has a clean cut-out, or else the piece
    that stands for a page in the shop that its stories are about.
    """
    order = "-published_at", "-pk"
    public = Post.objects.filter(public_condition())
    own = public.filter(opening=Post.Opening.PIECE, piece__isnull=False)
    covers = (
        PostPage.objects.filter(post__in=public)
        .annotate(
            piece=Coalesce("collection__cover__product", "category__cover__product")
        )
        .filter(piece__isnull=False)
        .order_by(*(f"-post__{name[1:]}" for name in order), "sortable_order")
    )
    choices = [
        *own.order_by(*order).values_list("topic", "piece", "cut"),
        *(
            (topic, piece, Post.Cut.USUAL)
            for topic, piece in covers.values_list("post__topic", "piece")
        ),
    ]
    rows = {
        (row.product_id, row.cut): row
        for row in PieceCutout.objects.filter(
            is_rough=False,
            product__in={piece for _, piece, _ in choices},
            product__is_adult=False,
        )
    }
    found: dict[int, PieceCutout] = {}
    used: set[int] = set()
    for topic, piece, cut in choices:
        if topic not in found and piece not in used and (piece, cut) in rows:
            found[topic] = rows[piece, cut]
            used.add(piece)
    return found


def search_posts(*, query: str, topic: Topic | None = None) -> QuerySet[Post]:
    """Find the public stories, of one topic or of all, that match query, best first.

    Every word must stand in a story's title, answer or text; the last one, still being
    typed, may be the beginning of a word there.

    Returns:
        list_posts rows with marked_title, the title, and excerpt, the passage of the
        text around the first match; in both every match sits between MARK_START and
        MARK_END, and neither is escaped. Empty when query has no words.
    """
    posts = list_posts(topic=topic)
    words = search_words(query)
    if not words:
        return posts.none()
    matching = text_query(words=words)
    return (
        posts.filter(search_vector=matching)
        .annotate(
            rank=SearchRank(F("search_vector"), matching),
            marked_title=SearchHeadline(
                "title",
                matching,
                config=SEARCH_CONFIG,
                start_sel=MARK_START,
                stop_sel=MARK_END,
                highlight_all=True,
            ),
            excerpt=SearchHeadline(
                "body_text",
                matching,
                config=SEARCH_CONFIG,
                start_sel=MARK_START,
                stop_sel=MARK_END,
                min_words=EXCERPT_MIN_WORDS,
                max_words=EXCERPT_MAX_WORDS,
            ),
        )
        .order_by("-rank", "-published_at", "-pk")
    )


def read_story_address(*, slug: str) -> StoryAddress:
    """Return what stands at an address: a story, its new address, or nothing.

    A chain of replaced stories is followed to the first one that readers can see. The
    address of a deleted story behaves as it did while the story was offline.
    """
    post = (
        Post.objects.filter(slug=slug)
        .select_related("topic", "photo", "piece", "replaced_by")
        .first()
    )
    if post is None:
        old = JournalRedirect.objects.filter(old_slug=slug, post__isnull=False)
        renamed = old.select_related("post__replaced_by").first()
        if renamed is None or renamed.post is None:
            return StoryAddress()
        post = renamed.post
        if is_public(post=post):
            return StoryAddress(moved_to=post)
    if is_public(post=post):
        return StoryAddress(post=post)
    target = _follow(post)
    if target is not None:
        return StoryAddress(moved_to=target)
    return StoryAddress(is_gone=post.offline_at is not None)


def list_cutouts(*, product_ids: Iterable[int]) -> dict[int, PieceCutout]:
    """Return pieces cut out the usual way, by product id. A rough one needs white."""
    rows = PieceCutout.objects.filter(product__in=product_ids, cut=Post.Cut.USUAL)
    return {row.product_id: row for row in rows}


def get_moved_topic(*, slug: str) -> Topic | None:
    """Return the topic that had this address before, or None."""
    old = JournalRedirect.objects.filter(old_slug=slug, topic__isnull=False)
    row = old.select_related("topic").first()
    return row.topic if row else None


def _follow(post: Post) -> Post | None:
    """Return the public story that takes the place of an offline one, if any."""
    seen = {post.pk}
    while post.offline_at is not None and post.replaced_by is not None:
        post = post.replaced_by
        if is_public(post=post):
            return post
        if post.pk in seen:
            break
        seen.add(post.pk)
    return None
