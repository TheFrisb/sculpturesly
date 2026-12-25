"""What the shop shows of the Journal: its stories beside pieces, lists and searches."""

from collections.abc import Container, Iterable
from dataclasses import dataclass
from typing import Any

from django.db.models import Q

from catalog.models import CollectionGroup, Product
from common.images import Picture
from common.search import search_words, text_query
from content.models import Post
from content.selectors import (
    list_posts,
    read_ai_mark,
    read_story_address,
    search_posts,
)
from discovery.selectors import (
    Page,
    PieceStory,
    PieceTraits,
    StoryCard,
    list_page_stories,
    list_piece_stories,
    list_story_cards,
)

FOUND_STORIES = 3


@dataclass(frozen=True, slots=True)
class ShopStory:
    """A story as the shop shows it.

    On its tile stands card.cutout, or else hangs picture. A story with neither has its
    title there.
    """

    card: StoryCard

    @property
    def picture(self) -> Picture | None:
        """Return the photo of the story or of its piece; None when neither shows."""
        photo = self.card.photo or self.card.piece_photo
        return photo.picture if photo is not None else None

    @property
    def focus(self) -> str:
        """Return the point of a cropped photo to keep in view, as CSS writes it."""
        photo = self.card.photo
        return f"{photo.focus_x}% {photo.focus_y}%" if photo is not None else "50% 50%"

    @property
    def mark(self) -> str:
        """Return the label of a photo that was made with AI, or an empty text."""
        photo = self.card.photo
        return read_ai_mark(photo=photo) if photo is not None else ""


@dataclass(frozen=True, slots=True)
class FoundStories:
    """The first stories that a search finds.

    words are those they hold: the ones that were typed or, when no story has these,
    the ones that the search read them as. is_about says whether one of the stories has
    all of them in its title or in its answer, and does not only mention them.
    """

    stories: list[ShopStory]
    words: str
    is_about: bool = False


def get_named_story(*, slug: str) -> Post | None:
    """Return the public story that has or had an address, or None."""
    address = read_story_address(slug=slug)
    return address.post or address.moved_to


def get_asked_story(*, pk: int | None) -> ShopStory | None:
    """Return the public story that a message is about; None when there is none."""
    posts = list_posts().filter(pk=pk) if pk is not None else []
    return next(iter(_show(posts)), None)


def get_piece_questions(
    *, product: Product, facts: Container[str], traits: PieceTraits | None = None
) -> dict[str, list[PieceStory]]:
    """Return the stories for the page of a piece, by the fact each stands beside.

    One that explains a fact which the page does not show stands with those about the
    piece as a whole.

    Args:
        facts: The values of Post.Fact that have a place on the page.
        traits: The answer of get_piece_traits, when the caller has it already.
    """
    questions: dict[str, list[PieceStory]] = {}
    for story in list_piece_stories(product=product, traits=traits):
        place = story.fact if story.fact in facts else Post.Fact.ABOUT.value
        questions.setdefault(place, []).append(story)
    return questions


def list_foot_stories(*, page: Page | None) -> list[ShopStory]:
    """Return the stories for the foot of a page of pieces.

    A page without a story of its own has those of the wider one over it, and an index
    page those of the collection that it lists.
    """
    if isinstance(page, CollectionGroup):
        page = page.listed_collection
    if page is None:
        return []
    posts = list_page_stories(page=page)
    if not posts and page.parent is not None:
        posts = list_page_stories(page=page.parent)
    return _show(posts)


def find_stories(
    *, query: str, read_as: str = "", is_typing: bool = False
) -> FoundStories:
    """Return the first stories that hold every word of a search, the best first.

    Args:
        read_as: The words as the shop's search corrected them, for when no story holds
            those that were typed.
        is_typing: Whether the last word may be the beginning of one. It is read as one
            in a finished search too, when no story holds the words as they stand.
    """
    for words in (query, read_as):
        posts = _list_holding(query=words, is_typing=is_typing)
        if posts:
            is_about = any(post.is_about for post in posts)
            return FoundStories(stories=_show(posts), words=words, is_about=is_about)
    return FoundStories(stories=[], words=query)


def _list_holding(*, query: str, is_typing: bool) -> list[Any]:
    """Return the first rows of search_posts, each with is_about.

    That is whether its title and its answer have the words, each as a whole.
    """
    words = search_words(query)
    if not words:
        return []
    found = search_posts(query=query).annotate(
        is_about=Q(search_vector=text_query(words=words, is_typing=False, weights="AB"))
    )
    if not is_typing:
        whole = found.filter(search_vector=text_query(words=words, is_typing=False))
        posts = list(whole[:FOUND_STORIES])
        if posts:
            return posts
    return list(found[:FOUND_STORIES])


def _show(posts: Iterable[Post]) -> list[ShopStory]:
    return [ShopStory(card=card) for card in list_story_cards(posts=posts)]
