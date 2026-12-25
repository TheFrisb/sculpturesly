import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from django.db import transaction
from django.utils.formats import date_format

from catalog.models import Product
from content.days import get_today
from content.documents import (
    PAGE_KINDS,
    Mentions,
    Node,
    get_attr,
    get_attrs,
    get_mentions,
    list_linked_words,
    walk,
)
from content.models import PieceCutout, Post, PostIssue, PostPhoto
from content.selectors import (
    FACTS_LAST,
    get_public_copy,
    list_problems,
    public_condition,
)
from content.services import cut_piece
from discovery.selectors.stories import (
    CROWD_CHOICE,
    PieceState,
    StoryParts,
    get_piece_row,
    get_story_parts,
    list_crowd_pieces,
    list_page_keys,
    list_stocked_pages,
)

logger = logging.getLogger(__name__)

TEXT_LETTERS = 300
RULE = ("page", "page_id", "material", "height", "price")
PICTURE_PROBLEMS = frozenset(
    {
        "no_photo",
        "no_description",
        "weak_description",
        "no_origin",
        "no_credit",
        "no_piece_named",
    }
)


@dataclass(frozen=True, slots=True)
class _Finding:
    """A reason to look at a story again; target tells it from others of its kind."""

    kind: PostIssue.Kind
    target: str
    text: str
    block: int | None = None


@dataclass(frozen=True, slots=True)
class _Named:
    """What the stories name, loaded.

    adult holds the names of the adult pieces among them, by id, and adult_photos those
    of the adult pieces that a photo shows, by the id of the photo. Readers see neither.
    """

    parts: StoryParts
    adult: dict[int, str]
    adult_photos: dict[int, str]


def check_stories(*, post: Post | None = None) -> int:
    """Look for what has gone wrong in the public stories since they were written.

    That is a piece that sold out, was deleted or was marked as adult, a link or a page
    that leads nowhere, a row that no piece in stock fits, a picture without its credit
    and facts nobody checked for a year. What is right again is taken off the list, and
    what somebody has seen and left as it is stays settled for as long as it lasts.

    Args:
        post: The one story to look at; None looks at all of them.

    Returns:
        How many open reasons there are in the stories looked at.
    """
    posts = Post.objects.filter(public_condition())
    if post is not None:
        posts = posts.filter(pk=post.pk)
    stories = list(posts)
    bodies = {row.pk: get_public_copy(post=row)["body"] for row in stories}
    named = _load(_collect(stories, bodies.values()))
    for row in stories:
        _store(row, list(_find(row, bodies[row.pk], named)))
    count = PostIssue.objects.filter(post__in=stories, settled_at=None).count()
    logger.info("%s stories checked, %s to look at", len(stories), count)
    return count


def prepare_crowds() -> int:
    """Cut out pieces for the ends of the Journal's pages, where a list needs one.

    Every page in the shop that a public story is about gets a piece without the
    ground of its photo, one of its first CROWD_CHOICE. A page whose choices all look
    rough keeps showing a photo.

    Returns:
        How many pieces were cut out.
    """
    count = 0
    posts = Post.objects.filter(public_condition()).order_by("-published_at", "-pk")
    known = set(
        PieceCutout.objects.filter(cut=Post.Cut.USUAL).values_list("product", flat=True)
    )
    for page in list_stocked_pages(keys=list_page_keys(posts=posts)):
        for piece in list_crowd_pieces(page=page.page)[:CROWD_CHOICE]:
            if piece.pk in known:
                continue
            known.add(piece.pk)
            if cut_piece(product=piece, cut=Post.Cut.USUAL) is not None:
                count += 1
    logger.info("%s pieces cut out for the ends of the Journal's pages", count)
    return count


def prepare_rows() -> int:
    """Cut out the pieces that stand in the rows of the public stories.

    The writing screen does it for the pieces of a story that is being written. A row
    with a rule shows others later, when pieces sell out or new ones arrive.

    Returns:
        How many pieces were cut out.
    """
    posts = list(Post.objects.filter(public_condition()))
    bodies = [get_public_copy(post=post)["body"] for post in posts]
    parts = get_story_parts(mentions=_collect(posts, bodies))
    pieces = {
        piece.pk: piece
        for post, body in zip(posts, bodies, strict=True)
        for piece in _list_row_pieces(post, body, parts)
    }
    known = PieceCutout.objects.filter(cut=Post.Cut.USUAL, product__in=pieces)
    for pk in known.values_list("product", flat=True):
        del pieces[pk]
    found = [cut_piece(product=piece, cut=Post.Cut.USUAL) for piece in pieces.values()]
    count = len([row for row in found if row is not None])
    logger.info("%s pieces cut out for the rows in the stories", count)
    return count


def _list_row_pieces(post: Post, body: Node, parts: StoryParts) -> Iterator[Product]:
    """Return the pieces in the rows of a story, as its page shows them."""
    shown: set[int] = set()
    if post.opening == Post.Opening.PIECE and post.piece_id:
        shown.add(post.piece_id)
    for node in body["content"]:
        if node["type"] != "pieceRow":
            continue
        row = get_piece_row(attrs=get_attrs(node), parts=parts, shown=shown)
        shown |= {piece.product.pk for piece in row.pieces}
        yield from (piece.product for piece in row.pieces)


def _collect(posts: Iterable[Post], bodies: Iterable[Node]) -> Mentions:
    """Return what several stories name, as if they were one."""
    posts = list(posts)
    whole = Mentions(
        pieces={post.piece_id for post in posts if post.piece_id},
        photos={post.photo_id for post in posts if post.photo_id},
    )
    for body in bodies:
        mentions = get_mentions(document=body)
        whole.photos |= mentions.photos
        whole.pieces |= mentions.pieces
        whole.pages |= mentions.pages
        whole.stories |= mentions.stories
    return whole


def _load(mentions: Mentions) -> _Named:
    pieces = Product.objects.filter(pk__in=mentions.pieces, is_adult=True)
    photos = PostPhoto.objects.filter(pk__in=mentions.photos, product__is_adult=True)
    return _Named(
        parts=get_story_parts(mentions=mentions),
        adult=dict(pieces.values_list("pk", "name")),
        adult_photos=dict(photos.values_list("pk", "product__name")),
    )


def _store(post: Post, findings: list[_Finding]) -> None:
    """Keep the list of a story equal to what was found, without reopening a row."""
    found: dict[tuple[str, str], _Finding] = {}
    for row in findings:
        short = replace(row, text=row.text[:TEXT_LETTERS])
        found.setdefault((row.kind, row.target), short)
    with transaction.atomic():
        for issue in post.issues.exclude(kind=PostIssue.Kind.REPORT):
            finding = found.pop((issue.kind, issue.target), None)
            if finding is None:
                issue.delete()
            elif (issue.text, issue.block) != (finding.text, finding.block):
                issue.text, issue.block = finding.text, finding.block
                issue.save(update_fields=["text", "block"])
        PostIssue.objects.bulk_create(
            PostIssue(
                post=post,
                kind=row.kind,
                target=row.target,
                text=row.text,
                block=row.block,
            )
            for row in found.values()
        )


def _find(post: Post, body: Node, named: _Named) -> Iterator[_Finding]:
    if post.opening == Post.Opening.PIECE and post.piece_id is None:
        text = "The piece beside the title was deleted."
        yield _Finding(PostIssue.Kind.LINK, "opening", text)
    elif post.opening == Post.Opening.PIECE and post.piece_id:
        yield from _find_piece(post.piece_id, None, named)
    if post.opening == Post.Opening.PHOTO and post.photo_id:
        yield from _find_photo(post.photo_id, None, named)
    for block, part in enumerate(body["content"]):
        for link, words in list_linked_words(part):
            yield from _find_link(link, words, block, named)
        if part["type"] == "pieceRow":
            yield from _find_row(part, block, named)
        for node in walk(part):
            if node["type"] == "photo":
                yield from _find_photo(get_attr(node, "photo"), block, named)
    for problem in list_problems(data=get_public_copy(post=post), post=post):
        if problem.code in PICTURE_PROBLEMS:
            place = "main" if problem.block is None else f"{problem.block}"
            yield _Finding(
                PostIssue.Kind.PICTURE,
                f"{place}:{problem.item}:{problem.code}",
                problem.text,
                problem.block,
            )
    if post.checked_on and post.checked_on < get_today() - FACTS_LAST:
        day = date_format(post.checked_on, "j F Y")
        yield _Finding(
            PostIssue.Kind.FACTS, "", f"Its facts were last checked on {day}."
        )


def _find_link(link: Node, words: str, block: int, named: _Named) -> Iterator[_Finding]:
    kind, pk = get_attr(link, "kind"), get_attr(link, "id")
    if kind == "piece":
        yield from _find_piece(pk, block, named)
    elif kind in PAGE_KINDS and (kind, pk) not in named.parts.pages:
        text = f"The page behind the link on “{words}” is closed."
        yield _Finding(PostIssue.Kind.PAGE, f"{kind}:{pk}", text, block)
    elif kind == "story" and pk not in named.parts.stories:
        text = f"The link on “{words}” leads to a story that readers cannot see."
        yield _Finding(PostIssue.Kind.LINK, f"story:{pk}", text, block)


def _find_piece(pk: int, block: int | None, named: _Named) -> Iterator[_Finding]:
    piece = named.parts.pieces.get(pk)
    if piece is None:
        text = "A piece was deleted."
        if pk in named.adult:
            text = f"“{named.adult[pk]}” is marked as adult, so readers do not see it."
        yield _Finding(PostIssue.Kind.LINK, f"piece:{pk}", text, block)
    elif piece.state == PieceState.GONE:
        text = f"“{piece.product.name}” is no longer sold."
        yield _Finding(PostIssue.Kind.LINK, f"piece:{pk}", text, block)
    elif piece.state == PieceState.SOLD_OUT:
        text = f"“{piece.product.name}” is sold out."
        yield _Finding(PostIssue.Kind.SOLD_OUT, f"piece:{pk}", text, block)


def _find_photo(pk: int | None, block: int | None, named: _Named) -> Iterator[_Finding]:
    if pk in named.adult_photos:
        name = named.adult_photos[pk]
        text = f"A photo of “{name}” does not show: the piece is marked as adult."
        yield _Finding(PostIssue.Kind.PICTURE, f"photo:{pk}", text, block)


def _find_row(node: Node, block: int, named: _Named) -> Iterator[_Finding]:
    attrs = get_attrs(node)
    for pk in attrs["ids"]:
        yield from _find_piece(pk, block, named)
    if attrs["ids"]:
        return
    key = (attrs["page"], attrs["page_id"])
    if attrs["page_id"] and key not in named.parts.pages:
        text = "The page that a row of pieces is filled from is closed."
        yield _Finding(PostIssue.Kind.PAGE, f"{key[0]}:{key[1]}", text, block)
    elif not get_piece_row(attrs=attrs, parts=named.parts).total:
        row = f"the row “{attrs['heading']}”" if attrs["heading"] else "a row"
        text = f"No piece in stock fits {row}, so readers do not see it."
        rule = ":".join(str(attrs[name] or "") for name in RULE)
        yield _Finding(PostIssue.Kind.ROW, f"row:{rule}", text, block)
