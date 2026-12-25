import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import count
from typing import Any

from django.db.models import BooleanField, F, Func, Q, QuerySet, Value
from django.utils import timezone

from catalog.models import Category, Collection, Product
from common.seo import SITE_NAME
from content.conversion import to_document
from content.documents import (
    PAGE_KINDS,
    Node,
    empty_story,
    get_anchors,
    get_attr,
    get_mentions,
    get_plain_text,
    get_words,
    list_lines,
    list_linked_words,
    list_links,
    to_address,
)
from content.models import (
    JournalRedirect,
    PieceCutout,
    Post,
    PostDraft,
    PostPhoto,
    PostVersion,
    Topic,
)
from content.prose import first_sentence, to_plain
from content.selectors.stories import is_public, is_scheduled

SEARCH_TITLE_LETTERS = 60
FIRST_SENTENCE_LETTERS = 120
MAIN_PHOTO_WIDTH = 1200
FACTS_LAST = timedelta(days=365)
UNDO_FOR = timedelta(hours=1)
RESERVED_ADDRESSES = frozenset({"draft", "topic", "how-we-write"})
EMPTY_DESCRIPTIONS = frozenset({"photo", "picture", "image", "a photo", "a picture"})


class Holds(Func):
    """Whether a JSON field holds something at a path of PostgreSQL's jsonpath."""

    function = "jsonb_path_exists"
    template = "%(function)s(%(expressions)s::jsonpath)"

    def __init__(self, field: str, path: str) -> None:
        super().__init__(F(field), Value(path), output_field=BooleanField())


@dataclass(frozen=True, slots=True)
class Problem:
    """Something that stops a story, with the place where it can be put right.

    field names the field of the story that it stands in, such as title or body. block
    is the part of the text, counted from 0, and item a photo inside that part, or the
    number of a fact.
    """

    code: str
    text: str
    field: str
    block: int | None = None
    item: int | None = None


@dataclass(frozen=True, slots=True)
class FactState:
    """A fact of a story and whether a person has compared it with its source.

    is_in_text is False once the sentence it was taken from has changed.
    """

    text: str
    source: str
    checked_on: date | None
    is_in_text: bool

    @property
    def is_checked(self) -> bool:
        """Return whether the fact was checked as it stands in the text."""
        return self.checked_on is not None and self.is_in_text


@dataclass(frozen=True, slots=True)
class ChosenPage:
    """A page in the shop that a story names.

    is_about: the story is shown on that page. is_on_pieces: the pages of its pieces
    link to the story beside the chosen fact. is_linked: the text links to it.
    """

    kind: str
    pk: int
    is_about: bool
    is_on_pieces: bool
    is_linked: bool


def get_working_copy(*, post: Post) -> dict[str, Any]:
    """Return what the writing screen opens: the draft, or else the public text."""
    draft = PostDraft.objects.filter(post=post).first()
    return draft.data if draft else get_public_copy(post=post)


def get_public_copy(*, post: Post) -> dict[str, Any]:
    """Return a story as readers see it, or will see it on its day."""
    version = post.versions.filter(published_at__isnull=False).first()
    if version is not None:
        return version.data
    return empty_story(
        title=to_plain(post.title)[:120],
        standfirst=to_plain(post.standfirst)[:300],
        slug=post.slug[:80] if post.published_at else "",
        topic=post.topic_id,
        opening=post.opening,
        piece=post.piece_id,
        cut=post.cut,
        photo=post.photo_id,
        photo_alt=post.photo_alt,
        photo_line=post.photo_line,
        body=get_body(post=post),
        sources=post.sources,
        pages=[
            {
                "kind": "category" if row.category_id else "collection",
                "id": row.category_id or row.collection_id,
                "is_about": True,
                "is_on_pieces": row.is_on_pieces,
            }
            for row in post.pages.all()
        ],
        search_title=post.search_title,
        search_description=post.search_description,
        short_name=post.short_name,
        fact=post.fact,
        question=post.question,
    )


def can_undo(*, post: Post, shown: list[PostVersion]) -> bool:
    """Return whether the last publishing of a story can still be taken back.

    That is while the story waits for its day, and for UNDO_FOR after readers got it. A
    text from before that is no longer kept cannot come back.

    Args:
        shown: The versions that readers got or will get, the newest first.
    """
    if not shown or not (is_public(post=post) or is_scheduled(post=post)):
        return False
    since, first = shown[0].published_at, post.published_at
    if since is None or first is None or (len(shown) == 1 and first < since):
        return False
    return since > timezone.now() - UNDO_FOR


def list_posts_with_photo(
    *, photo: PostPhoto, with_versions: bool = False
) -> QuerySet[Post]:
    """Return the stories that show a photo, or will once their working copy is public.

    Args:
        with_versions: Also those that show it in an older version only.
    """
    path = f"$.**.attrs ? (@.photo == {photo.pk:d})"
    shown = (
        Q(photo=photo)
        | Q(draft__data__photo=photo.pk)
        | Holds("body", path)
        | Holds("draft__data", path)
    )
    if with_versions:
        shown |= Q(versions__data__photo=photo.pk) | Holds("versions__data", path)
    return Post.objects.filter(pk__in=Post.objects.filter(shown).values("pk"))


def get_body(*, post: Post) -> Node:
    """Return the text of a story; one from before Post.body is put together here."""
    return post.body or to_document(sections=post.sections.all())


def list_facts(*, data: dict[str, Any]) -> list[FactState]:
    """Return the facts of a working copy and whether each is still checked."""
    words = _squash(
        " ".join(
            [
                data["title"],
                data["standfirst"],
                data["photo_line"],
                *list_lines(document=data["body"]),
            ]
        )
    )
    return [
        FactState(
            text=row["text"],
            source=row["source"],
            checked_on=date.fromisoformat(row["checked_on"])
            if row["checked_on"]
            else None,
            is_in_text=_squash(row["text"]) in words,
        )
        for row in data["facts"]
    ]


def list_chosen_pages(*, data: dict[str, Any]) -> list[ChosenPage]:
    """Return the pages in the shop that a working copy names.

    First come those that a row of pieces is filled from, then those that the text links
    to, in reading order, then those that the writer added. The first one is the main
    subject of the story. A page counts as one the story is about until the writer says
    that the text only mentions it, and the pages of its pieces link to the story only
    when the writer says so.
    """
    chosen = {(row["kind"], row["id"]): row for row in data["pages"] if row["id"]}
    linked = [
        link for link in list_links(document=data["body"]) if link[0] in PAGE_KINDS
    ]
    filled = [
        (get_attr(node, "page"), get_attr(node, "page_id"))
        for node in data["body"]["content"]
        if node["type"] == "pieceRow" and get_attr(node, "page_id")
    ]
    added = [key for key, row in chosen.items() if row["is_about"]]
    return [
        ChosenPage(
            kind=kind,
            pk=pk,
            is_about=chosen.get((kind, pk), {}).get("is_about", True),
            is_on_pieces=chosen.get((kind, pk), {}).get("is_on_pieces", False),
            is_linked=(kind, pk) in linked,
        )
        for kind, pk in dict.fromkeys([*filled, *linked, *added])
    ]


def get_named_pieces(*, data: dict[str, Any]) -> set[int]:
    """Return the ids of the pieces in a working copy, with the one beside its title."""
    pieces = get_mentions(document=data["body"]).pieces
    is_beside = data["opening"] == Post.Opening.PIECE and data["piece"]
    return pieces | ({data["piece"]} if is_beside else set())


def list_problems(*, data: dict[str, Any], post: Post) -> list[Problem]:
    """Return everything that stops a working copy from going public."""
    problems = [
        *_missing_parts(data),
        *_picture_problems(data),
        *_text_problems(data["body"]),
    ]
    if data["slug"] and is_address_taken(slug=data["slug"], post=post):
        problems.append(
            Problem("address_taken", "Another story has this address.", "slug")
        )
    if data["title"].strip() and not (data["slug"] or to_address(words=data["title"])):
        problems.append(
            Problem(
                "no_address",
                "The story has no address, because its title has no Latin letters.",
                "slug",
            )
        )
    open_facts = [
        number
        for number, fact in enumerate(list_facts(data=data))
        if not fact.is_checked
    ]
    if open_facts:
        text = (
            "One fact is not checked. Check it, or take it out of the story."
            if len(open_facts) == 1
            else f"{len(open_facts)} facts are not checked. Check them, or take them "
            "out of the story."
        )
        problems.append(Problem("open_facts", text, "facts", item=open_facts[0]))
    return problems


def list_advice(*, data: dict[str, Any]) -> list[Problem]:
    """Return what could be better in a working copy and does not stop it."""
    advice = []
    title = f"{data['search_title'] or data['title']} · {SITE_NAME}"
    if len(title) > SEARCH_TITLE_LETTERS:
        advice.append(
            Problem(
                "long_search_title",
                f"The search title has {len(title)} letters, with the name of the "
                f"shop. After {SEARCH_TITLE_LETTERS} the rest may be cut off.",
                "search_title",
            )
        )
    sentence = first_sentence(data["standfirst"])
    if len(sentence) > FIRST_SENTENCE_LETTERS:
        advice.append(
            Problem(
                "long_first_sentence",
                f"The first sentence has {len(sentence)} letters. Keep it under "
                f"{FIRST_SENTENCE_LETTERS}.",
                "standfirst",
            )
        )
    if data["opening"] == Post.Opening.PHOTO and data["photo"]:
        photo = PostPhoto.objects.filter(pk=data["photo"]).first()
        if photo is not None and photo.width < MAIN_PHOTO_WIDTH:
            advice.append(
                Problem(
                    "small_main_picture",
                    f"The main picture is {photo.width} px wide. Google asks for "
                    f"{MAIN_PHOTO_WIDTH:,} px or more.",
                    "photo",
                )
            )
    if data["opening"] == Post.Opening.PIECE and _is_rough(data):
        advice.append(
            Problem(
                "rough_cutout",
                "The piece did not come out of its photo cleanly, so the photo is "
                "shown as it is. Another cut may do it, or a photo of your own.",
                "piece",
            )
        )
    if not list_chosen_pages(data=data):
        advice.append(Problem("no_page", "No page in the shop linked.", "body"))
    return [*advice, *_advise_on_pieces(data)]


def _advise_on_pieces(data: dict[str, Any]) -> Iterator[Problem]:
    """Say what a story with a place beside pieces lacks to stand on their pages."""
    if not data["fact"]:
        return
    if not data["question"].strip():
        yield Problem(
            "no_question",
            "The question beside a piece is missing, so no page of a piece shows the "
            "story.",
            "question",
        )
    elif not get_named_pieces(data=data) and not any(
        page.is_about and page.is_on_pieces for page in list_chosen_pages(data=data)
    ):
        yield Problem(
            "no_piece_chosen",
            "The text names no piece, and no page is ticked under “True for the pieces "
            "of”. So no page of a piece shows the story.",
            "truth",
        )


def propose_address(*, title: str, post: Post) -> str:
    """Return an address made from a title that no other story has.

    A title without Latin letters or numbers gives none: "".
    """
    base = to_address(words=title)
    if not base:
        return ""
    names = (base if number == 1 else f"{base}-{number}" for number in count(1))
    return next(name for name in names if not is_address_taken(slug=name, post=post))


def is_address_taken(*, slug: str, post: Post) -> bool:
    """Return whether an address belongs to another story, now or before."""
    return (
        slug in RESERVED_ADDRESSES
        or Post.objects.filter(slug=slug).exclude(pk=post.pk).exists()
        or JournalRedirect.objects.filter(old_slug=slug, post__isnull=False)
        .exclude(post=post.pk)
        .exists()
    )


def _missing_parts(data: dict[str, Any]) -> list[Problem]:
    problems = []
    if not data["title"].strip():
        problems.append(Problem("no_title", "The story has no title.", "title"))
    if not data["standfirst"].strip():
        problems.append(
            Problem(
                "no_answer", "The story has no answer under the title.", "standfirst"
            )
        )
    if not get_plain_text(document=data["body"]):
        problems.append(
            Problem("no_text", "The story has no text under the answer.", "body")
        )
    if not Topic.objects.filter(pk=data["topic"]).exists():
        problems.append(Problem("no_topic", "No topic is chosen.", "topic"))
    return problems


def _picture_problems(data: dict[str, Any]) -> list[Problem]:
    """Return what the main picture and the pictures in the text still lack."""
    places = []
    if data["opening"] == Post.Opening.PHOTO:
        places.append((data["photo"], data["photo_alt"], None, None))
    for block, node in enumerate(data["body"]["content"]):
        if node["type"] == "pictures":
            places += [
                (get_attr(photo, "photo"), get_attr(photo, "alt"), block, item)
                for item, photo in enumerate(node["content"])
            ]
    photos = PostPhoto.objects.in_bulk([place[0] for place in places if place[0]])
    problems = []
    if data["opening"] == Post.Opening.PIECE and not _listed_pieces([data["piece"]]):
        problems.append(
            Problem(
                "no_piece", "The piece beside the title is still to be chosen.", "piece"
            )
        )
    for pk, alt, block, item in places:
        field = "photo" if block is None else "body"
        photo = photos.get(pk)
        if photo is None:
            problems.append(
                Problem(
                    "no_photo", "A photo is still to be chosen.", field, block, item
                )
            )
            continue
        name = photo.title or photo.name or "photo"
        described = alt.strip()
        if not described:
            text = f"The picture “{name}” has no description."
            problems.append(Problem("no_description", text, field, block, item))
        elif described.lower().rstrip(".") in EMPTY_DESCRIPTIONS:
            text = (
                f"“{described}” does not say what the picture shows. Name the thing "
                "and what it does."
            )
            problems.append(Problem("weak_description", text, field, block, item))
        if not photo.origin:
            text = f"The picture “{name}” does not say where it comes from."
            problems.append(Problem("no_origin", text, field, block, item))
        elif photo.origin == PostPhoto.Origin.MUSEUM and not (
            photo.holder and photo.licence
        ):
            text = f"The picture “{name}” names no museum or no licence."
            problems.append(Problem("no_credit", text, field, block, item))
        elif photo.origin == PostPhoto.Origin.SCENE and photo.product_id is None:
            text = f"The picture “{name}” does not name its piece."
            problems.append(Problem("no_piece_named", text, field, block, item))
    return problems


def _text_problems(document: Node) -> list[Problem]:
    """Return the links that lead nowhere and the places that are not settled.

    An empty place for a photo still to be taken stops nothing: readers do not see it.
    """
    problems = []
    anchors = {f"#{name}" for name in get_anchors(document=document)}
    known = _known_targets(list_links(document=document))
    gaps = []
    for block, part in enumerate(document["content"]):
        if part["type"] == "gap" and get_attr(part, "kind") != "photo":
            gaps.append(block)
        elif part["type"] == "heading" and not get_words(part).strip():
            problems.append(
                Problem(
                    "empty_heading", "A section heading has no words.", "body", block
                )
            )
        elif part["type"] == "pieceRow" and not (
            get_attr(part, "ids") or get_attr(part, "page_id")
        ):
            problems.append(
                Problem(
                    "empty_row", "A row of pieces is still to be filled.", "body", block
                )
            )
        problems += [
            Problem("dead_link", f"The link on “{words}” leads nowhere.", "body", block)
            for link, words in list_linked_words(part)
            if not _leads_somewhere(link, anchors, known)
        ]
    if gaps:
        text = (
            "One place in the text is not settled."
            if len(gaps) == 1
            else f"{len(gaps)} places in the text are not settled."
        )
        problems.append(Problem("gaps", text, "body", gaps[0]))
    return problems


def _leads_somewhere(
    mark: Node, anchors: set[str], known: set[tuple[str, int]]
) -> bool:
    kind = get_attr(mark, "kind")
    if kind != "address":
        return (kind, get_attr(mark, "id")) in known
    address = get_attr(mark, "address")
    if address.startswith("#"):
        return address in anchors
    return bool(address)


def _known_targets(links: Sequence[tuple[str, int]]) -> set[tuple[str, int]]:
    """Return those of the linked pages, pieces and stories that readers can open.

    A story counts from the day it is written: a link to one that is not public yet
    shows as plain words until it is.
    """
    ids: dict[str, list[int]] = {}
    for kind, pk in links:
        ids.setdefault(kind, []).append(pk)
    found = {
        "piece": _listed_pieces(ids.get("piece", [])),
        "category": Category.objects.filter(
            pk__in=ids.get("category", []), is_active=True
        ).values_list("pk", flat=True),
        "collection": Collection.objects.filter(
            pk__in=ids.get("collection", []), is_published=True
        ).values_list("pk", flat=True),
        "story": Post.objects.filter(
            pk__in=ids.get("story", []), deleted_at__isnull=True
        ).values_list("pk", flat=True),
    }
    return {(kind, pk) for kind, pks in found.items() for pk in pks}


def _is_rough(data: dict[str, Any]) -> bool:
    return PieceCutout.objects.filter(
        product=data["piece"], cut=data["cut"], is_rough=True
    ).exists()


def _listed_pieces(ids: Sequence[int | None]) -> list[int]:
    products = Product.objects.filter(pk__in=ids, is_published=True, is_adult=False)
    return list(products.values_list("pk", flat=True))


def _squash(text: str) -> str:
    """Return text with single spaces and plain quotation marks, for comparing."""
    plain = text.translate(str.maketrans("‘’“”", "''\"\""))
    return re.sub(r"\s+", " ", plain).strip()
