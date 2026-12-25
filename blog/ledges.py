"""How stories stand together on the pages of the Journal, whatever their number."""

from collections.abc import Sequence
from dataclasses import dataclass

from blog.letters import measure_longest_word
from common import images
from content.models import PieceCutout
from discovery.selectors import Photo, StoryCard

LONG_TITLE = 45
SHORT_TITLE = 29
WORDS_ASPECT = 0.8
WORDS_ROOM = 0.95
LEAD_ROOM = 1.6
SLENDER_TOP = 0.35
HEIGHTS = (230, 420)
LARGE_HEIGHTS = (320, 560)
WALL = 5
WALL_OF_SIX = 4
PAGE_SIZE = 12
SMALLEST_PAGE = 3


@dataclass(frozen=True, slots=True)
class Stand:
    """A story on a ledge: its piece, its photo as a print, or its title on a card.

    On a phone two pieces that follow each other share a row, so is_half says whether
    this one does. aspect is the width of what stands there for a height of one, and
    room how much of the row it asks for on a wide screen.
    """

    card: StoryCard
    is_lead: bool
    is_half: bool
    aspect: float
    room: float

    @property
    def title_length(self) -> str:
        """Return long or short for a title that needs smaller or larger letters."""
        return title_length(title=self.card.post.title)

    @property
    def word(self) -> float:
        """Return the width of the widest word of the title in em, for its card."""
        return measure_longest_word(text=self.card.post.title)

    @property
    def is_slender(self) -> bool:
        """Return whether the piece leaves room beside its top, so that it may grow."""
        cutout = self.card.cutout
        return cutout is not None and cutout.top_share <= SLENDER_TOP

    @property
    def classes(self) -> str:
        """Return the class names of its element."""
        topic = self.card.post.topic
        names = {
            f"is-{self.card.kind}": True,
            f"t-{topic.colour if topic else ''}": topic is not None,
            "is-half" if self.is_half else "is-row": True,
            "is-lead": self.is_lead,
            "is-slender": self.is_slender,
            f"is-{self.title_length}": bool(self.title_length),
        }
        return " ".join(["j-stand", *(name for name, holds in names.items() if holds)])

    @property
    def style(self) -> str:
        """Return its measures as the custom properties that the stylesheet reads."""
        return write_style(
            cutout=self.card.cutout, a=self.aspect, room=self.room, word=self.word
        )

    @property
    def sizes(self) -> str:
        """Return how wide its picture is shown, for the browser to choose a file."""
        return write_sizes(aspect=self.aspect, is_large=self.is_lead)


def title_length(*, title: str) -> str:
    """Return long, short or nothing for the length of a title."""
    if len(title) > LONG_TITLE:
        return "long"
    return "short" if len(title) < SHORT_TITLE else ""


def set_ledge(*, cards: Sequence[StoryCard], has_lead: bool = False) -> list[Stand]:
    """Return the stories of one row, each with the room that it needs."""
    stands: list[Stand] = []
    for number, card in enumerate(cards):
        is_lead = has_lead and number == 0
        aspect = get_aspect(card=card)
        room = _get_room(card.kind, aspect)
        stands.append(
            Stand(
                card=card,
                is_lead=is_lead,
                is_half=_is_half(cards, stands, is_lead),
                aspect=round(aspect, 3),
                room=round(max(room, 1.0) * LEAD_ROOM if is_lead else room, 2),
            )
        )
    return stands


def set_ledges(*, cards: Sequence[StoryCard]) -> list[list[Stand]]:
    """Return the rows of a list: three or four stories to a row, never one alone."""
    rows = []
    start = 0
    for count in split_rows(count=len(cards)):
        rows.append(set_ledge(cards=cards[start : start + count]))
        start += count
    return rows


def split_rows(*, count: int) -> list[int]:
    """Return how many stories stand in each row, three or four where that works out."""
    rows = []
    while count > 0:
        row = 3 if count in {3, 5, 6, 9} else min(4, count)
        rows.append(row)
        count -= row
    return rows


def split_pages(*, total: int) -> list[tuple[int, int]]:
    """Return where each page of a list begins and ends.

    One or two stories that would be left for a page of their own stand on the page
    before.
    """
    pages = []
    start = 0
    while True:
        end = start + PAGE_SIZE
        if total - end < SMALLEST_PAGE:
            end = total
        pages.append((start, end))
        if end >= total:
            return pages
        start = end


def count_on_wall(*, total: int) -> int:
    """Return how many of the newest stories stand on the wall of a page.

    With six, four stand there, so that two are left for a row of their own.
    """
    return WALL_OF_SIX if total == WALL + 1 else min(WALL, total)


def get_aspect(*, card: StoryCard) -> float:
    """Return the width of what stands beside a title divided by its height."""
    if card.cutout is not None:
        return _divide(card.cutout.width, card.cutout.height)
    if card.photo is not None:
        return _divide(card.photo.width, card.photo.height)
    if card.piece_photo is not None:
        return images.get_aspect(name=str(card.piece_photo.image.name)) or 1.0
    return WORDS_ASPECT


def get_cutout_aspect(
    *, cutout: PieceCutout | None, photo: Photo | None = None
) -> float:
    """Return the shape of a cut-out, or of the photo that stands in its place.

    Without either, and for a photo that cannot be read, that is a square.
    """
    if cutout is not None:
        return round(_divide(cutout.width, cutout.height), 3)
    if photo is not None:
        return images.get_aspect(name=photo.picture.smallest) or 1.0
    return 1.0


def write_style(*, cutout: PieceCutout | None = None, **measures: float) -> str:
    """Return measures as custom properties, with the outline that casts the shadow.

    Args:
        **measures: Their names without the two dashes.
    """
    parts = [f"--{name}: {value:g}" for name, value in measures.items() if value]
    if cutout is not None:
        parts.append(f"--img: url('{cutout.outline.url}')")
    return "; ".join(parts)


def write_sizes(*, aspect: float, is_large: bool = False) -> str:
    """Return how wide a picture of this shape is shown, as an img says it in sizes."""
    phone, laptop = LARGE_HEIGHTS if is_large else HEIGHTS
    return f"(min-width: 62.5rem) {laptop * aspect:.0f}px, {phone * aspect:.0f}px"


def _divide(width: int, height: int) -> float:
    return width / height if width and height else 1.0


def _get_room(kind: str, aspect: float) -> float:
    match kind:
        case "piece":
            return max(0.74, min(aspect, 1.0))
        case "photo":
            return max(0.8, min(aspect, 1.25))
    return WORDS_ROOM


def _is_half(
    cards: Sequence[StoryCard], stands: Sequence[Stand], is_lead: bool
) -> bool:
    """Return whether the next story shares its row on a phone.

    Pieces pair up from the left: one follows an unpaired piece or leads another.
    """
    number = len(stands)
    if is_lead or cards[number].kind != "piece":
        return False
    before = 0
    for stand in reversed(stands):
        if stand.is_lead or stand.card.kind != "piece":
            break
        before += 1
    if before % 2:
        return True
    return number + 1 < len(cards) and cards[number + 1].kind == "piece"
