import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from discovery.selectors import Photo, QuickLink, QuickLinks

WIDE = "wide"
WIDEST = "widest"
WIDER = 1.4
WIDE_LETTERS = 17
WIDEST_LETTERS = 22
WIDE_WORD = re.compile(r"\w{11}")
LONG_LETTERS = 20
LONG_WORD = 10
SIDE_BY_SIDE = 11
MARGIN = 1.1
IN_VIEW = {
    "slim": (3.5, 3.3),
    "phone": (4.5, 3.5),
    "broad": (6.5, 5.5),
    "tablet": (7.5, 5.5),
    "laptop": (9, 7),
    "desk": (9.5, 8.5),
}


@dataclass(frozen=True, slots=True)
class Picture:
    """A picture over the pieces, with its address. width is "" for a short name."""

    slug: str
    name: str
    total: int
    url: str
    is_current: bool
    is_whole: bool
    photo: Photo | None
    width: str


@dataclass(frozen=True, slots=True)
class PictureRow:
    """The pictures over the pieces of a page, on one line at every width.

    is_filter tells pictures that set a filter from those that open pages. more counts
    the parts without a picture, which the filter key holds. A row that is_sliding is
    too long for a wide screen as well, and one that is_alone offers no choice. style
    holds how many pictures stand in view, by the names of IN_VIEW.
    """

    label: str
    pictures: list[Picture]
    key: str
    more: int
    is_filter: bool
    is_sliding: bool
    is_alone: bool
    style: str


def get_picture_row(
    *, links: QuickLinks | None, get_url: Callable[[QuickLink], str]
) -> PictureRow | None:
    """Lay out the pictures of a page, or return None without any.

    Args:
        get_url: Returns the address of a picture.
    """
    if links is None:
        return None
    pictures = [
        Picture(
            slug=link.slug,
            name=link.name,
            total=link.total,
            url=get_url(link),
            is_current=link.is_current,
            is_whole=link.photo is None and link is links.links[0],
            photo=link.photo,
            width=_get_width(name=link.name) if link.photo is not None else "",
        )
        for link in links.links
    ]
    count = len(pictures) + bool(links.more)
    units = [WIDER if picture.width else 1.0 for picture in pictures]
    if links.more:
        units.append(1.0)
    is_long = any(_is_long(name=picture.name) for picture in pictures[:SIDE_BY_SIDE])
    return PictureRow(
        label=links.label,
        pictures=pictures,
        key=links.key,
        more=links.more,
        is_filter=bool(links.key),
        is_sliding=count > SIDE_BY_SIDE,
        is_alone=count < 2,
        style=";".join(
            f"--{name}:{_cut(units=units, wanted=wanted[is_long]):.4g}"
            for name, wanted in IN_VIEW.items()
        ),
    )


def _get_width(*, name: str) -> str:
    """Return how much room a name takes under its picture."""
    if len(name) > WIDEST_LETTERS:
        return WIDEST
    if len(name) > WIDE_LETTERS or WIDE_WORD.search(name):
        return WIDE
    return ""


def _is_long(*, name: str) -> bool:
    """Return whether a name needs fewer pictures beside it."""
    return len(name) > LONG_LETTERS or any(
        len(word) > LONG_WORD for word in name.split()
    )


def _cut(*, units: Sequence[float], wanted: float) -> float:
    """Return how many pictures stand in view, close to wanted.

    The edge of the window goes through the middle of a picture, never between two,
    which shows that more follow. A row that fits keeps its MARGIN at the end.
    """
    end = nearest = 0.0
    for unit in units:
        middle = end + unit / 2
        if abs(middle - wanted) < abs(nearest - wanted):
            nearest = middle
        end += unit
    return max(wanted, end * MARGIN) if end <= wanted else nearest
