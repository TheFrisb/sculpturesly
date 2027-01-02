"""What the page of a story shows, to readers and in the preview."""

from dataclasses import dataclass
from typing import Any

from django.urls import reverse

from blog.credits import Credit, describe_piece, read_credit
from blog.ledges import (
    SLENDER_TOP,
    get_aspect,
    set_ledge,
    title_length,
    write_sizes,
    write_style,
)
from blog.letters import measure_longest_word
from blog.markup import story_data
from blog.pictures import get_shared_pictures
from blog.rendering import draw_text
from common.money import format_money
from common.seo import absolute_url
from content.models import Post, PostPhoto
from content.prose import first_sentence
from content.selectors import (
    get_body,
    is_finished,
    list_chosen_pages,
    list_sources,
    list_topics,
)
from discovery.selectors import (
    PieceState,
    StoryCard,
    StoryPiece,
    get_lowest_price,
    get_story_photos,
    get_story_pieces,
    list_crowd,
    list_next_stories,
    list_page_keys,
    list_stocked_pages,
    list_story_cards,
)
from discovery.selectors import StoryPage as ShopPage

SHOP_PAGES = 4
SHORT_ANSWER = 22
LANGUAGES = {
    "bg": "Bulgarian",
    "cs": "Czech",
    "de": "German",
    "el": "Greek",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "la": "Latin",
    "nl": "Dutch",
    "pl": "Polish",
    "pt": "Portuguese",
}


@dataclass(frozen=True, slots=True)
class Opening:
    """What stands beside the title of a story.

    piece is the one that stands there, whether cut out or as a photo; photo is the
    story's own photo with its credit. Without both the title stands alone.
    """

    card: StoryCard
    aspect: float
    piece: StoryPiece | None
    photo: PostPhoto | None
    credit: Credit | None

    @property
    def kind(self) -> str:
        """Return what stands there: piece, print, photo or words."""
        if self.piece is not None:
            return "piece" if self.card.cutout is not None else "print"
        return "photo" if self.photo is not None else "words"

    @property
    def is_slender(self) -> bool:
        """Return whether the piece leaves room beside its top."""
        cutout = self.card.cutout
        return cutout is not None and cutout.top_share <= SLENDER_TOP

    @property
    def alt(self) -> str:
        """Return what the picture of the piece shows: its name, material and size."""
        if self.piece is None:
            return ""
        product = self.piece.product
        parts = [product.name, describe_piece(product=product)]
        return ", ".join(part for part in parts if part)

    @property
    def credit_words(self) -> str:
        """Return the credit of the photo as plain words, empty without one."""
        return str(self.credit) if self.credit else ""

    @property
    def style(self) -> str:
        """Return the measures that the stylesheet reads."""
        word = measure_longest_word(text=self.card.post.title)
        return write_style(cutout=self.card.cutout, a=self.aspect, word=word)

    @property
    def sizes(self) -> str:
        """Return how wide the piece is shown, for the browser to choose a file."""
        return write_sizes(aspect=self.aspect, is_large=True)

    @property
    def focus(self) -> str:
        """Return which part of the photo stays in view where it is cropped."""
        if self.photo is None:
            return ""
        return f"object-position: {self.photo.focus_x}% {self.photo.focus_y}%"


@dataclass(frozen=True, slots=True)
class ShopLink:
    """The first page in the shop that a story is about, with its lowest price."""

    page: ShopPage
    lowest: str


@dataclass(frozen=True, slots=True)
class Source:
    """An entry of the list of sources. language is empty for one in English."""

    name: str
    address: str
    language: str
    code: str


def get_story_context(
    *, post: Post, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Return what the page of a story shows.

    Args:
        data: In the preview, the working copy that post was filled with and not saved.
            What is for readers and search engines only is then left out, and the places
            that the writer has not settled are shown.
    """
    is_preview = data is not None
    if data is None:
        keys = list_page_keys(posts=[post])
    else:
        pages = list_chosen_pages(data=data)
        keys = [(page.kind, page.pk) for page in pages if page.is_about]
    opening = _get_opening(post)
    piece = opening.piece
    text = draw_text(
        document=get_body(post=post),
        shown=[piece.product.pk] if piece else [],
        is_preview=is_preview,
    )
    stocked = list_stocked_pages(keys=keys)
    following = list_next_stories(post=post, keys=keys)
    context = {
        "post": post,
        "topic": post.topic,
        "topics": list_topics(),
        "opening": opening,
        "text": text,
        "title_length": title_length(title=post.title),
        "first_words": _get_first_words(post),
        "shop_page": _get_shop_page(stocked),
        "sources": [_read_source(row) for row in list_sources(post=post)],
        "has_pieces": text.has_pieces
        or (piece is not None and piece.state != PieceState.GONE),
        "has_viewer": text.has_pictures,
        "crowd": list_crowd(
            keys=keys, stocked=stocked, more=following, limit=SHOP_PAGES
        ),
        "next": set_ledge(cards=list_story_cards(posts=following)),
        "is_preview": is_preview,
        "canonical": absolute_url(reverse("blog:post", args=[post.slug])),
    }
    if is_preview:
        return context
    pictures = get_shared_pictures(post=post)
    return context | {
        "shared_pictures": pictures.links,
        "structured_data": story_data(post=post, pictures=pictures.search),
        "properties": get_story_properties(post=post),
    }


def get_story_properties(*, post: Post) -> dict[str, Any]:
    """Return what every event about a story says of it."""
    return {
        "story": post.pk,
        "name": post.title,
        "topic": post.topic.slug if post.topic else "",
        "is_finished": is_finished(post=post),
    }


def _get_opening(post: Post) -> Opening:
    card = list_story_cards(posts=[post])[0]
    piece = None
    if post.opening == Post.Opening.PIECE and post.piece_id:
        piece = get_story_pieces(ids=[post.piece_id]).get(post.piece_id)
    photo = None
    if card.photo is not None:
        photo = get_story_photos(ids=[card.photo.pk]).get(card.photo.pk)
    return Opening(
        card=card,
        aspect=round(get_aspect(card=card), 3),
        piece=piece if card.kind != "words" else None,
        photo=photo,
        credit=read_credit(photo=photo) if photo else None,
    )


def _get_first_words(post: Post) -> tuple[str, str]:
    """Return a very short first sentence of the answer and the rest of it.

    The first one is empty when the answer does not begin with so short a sentence.
    """
    answer = " ".join(post.standfirst.split())
    first = first_sentence(answer)
    if len(first) > SHORT_ANSWER or first == answer:
        return "", answer
    return first, answer[len(first) :].strip()


def _get_shop_page(pages: list[ShopPage]) -> ShopLink | None:
    if not pages:
        return None
    lowest = get_lowest_price(page=pages[0].page)
    return ShopLink(page=pages[0], lowest=format_money(lowest) if lowest else "")


def _read_source(row: dict[str, str]) -> Source:
    """Return a source by its name, or by its address when it has none."""
    code, address = row.get("language", ""), row.get("address", "").strip()
    names = (row.get(name, "").strip() for name in ("who", "title"))
    return Source(
        name=": ".join(name for name in names if name) or address,
        address=address,
        language=LANGUAGES.get(code, ""),
        code=code,
    )
