from dataclasses import dataclass
from math import ceil

from catalog.models import ProductImage, ProductVariant
from catalog.selectors import KIND_SLUG, ProductDetail
from common.images import get_outline, get_size

EYE_LEVEL = 150
HEADROOM = 1.02
LYING_RATIO = 0.5
CLOSE_ASPECT = 1.1
CLOSE_MARGIN = 0.12
CLOSE_PIXELS = 600
MARK_CLEARANCE = 0.05
SMALL_HEIGHT = 45
MIDDLE_HEIGHT = 130
TALLEST_HUNG = 165
HANGING_KINDS = frozenset(
    {
        "candle-sconces",
        "coat-hooks",
        "door-knockers",
        "hanging-lamps",
        "holy-water-fonts",
        "mirrors",
        "pot-racks",
        "ships-wheels",
        "towel-rings-roll-holders",
        "wall-crosses",
        "wall-lamps",
        "wall-panels-plaques",
        "wall-shelves-brackets",
    }
)


@dataclass(frozen=True, slots=True)
class Thing:
    """Something everybody knows the size of, in centimetres.

    key names its drawing in size_drawing.html, phrase is the name within a sentence.
    """

    key: str
    name: str
    phrase: str
    width: float
    height: float


MUG = Thing(key="mug", name="Coffee mug", phrase="a coffee mug", width=12, height=9.5)
BOTTLE = Thing(
    key="bottle", name="Wine bottle", phrase="a wine bottle", width=7.5, height=30
)
CHAIR = Thing(
    key="chair", name="Dining chair", phrase="a dining chair", width=43, height=90
)
DOOR = Thing(key="door", name="Room door", phrase="a room door", width=83, height=203)


@dataclass(frozen=True, slots=True)
class SizeDrawing:
    """A piece beside things of a known size, in centimetres for the stylesheet.

    bottom is the height above the floor at which the piece begins, top the height that
    the drawing reaches and span the width of all that stands in it. eye_level is the
    height of the middle of a hung piece, None for one that stands.
    """

    things: list[Thing]
    width: float
    height: float
    bottom: float
    top: float
    span: float
    eye_level: int | None


@dataclass(frozen=True, slots=True)
class Stance:
    """How the photo of a piece is laid so that the piece alone fills its box.

    left, top and width are percentages of the box, for the photo inside it.
    """

    aspect: float
    left: float
    top: float
    width: float


@dataclass(frozen=True, slots=True)
class CloseView:
    """The upper part of a cut-out photo, and how the photo is laid in that frame.

    aspect is the width of the frame divided by its height; left and width are
    percentages of its width, top of its height.
    """

    aspect: float
    left: float
    top: float
    width: float


@dataclass(frozen=True, slots=True)
class Ruler:
    """A ruler beside a piece, in centimetres.

    figures are the marks that carry a number. One that the height of the piece would
    cover carries none.
    """

    height: float
    step: int
    top: int
    figures: list[int]


def is_hanging(*, detail: ProductDetail) -> bool:
    """Return whether a piece hangs, by its kind; the tallest ones lean or stand."""
    height = detail.variant.height_mm if detail.variant else None
    if height and height / 10 > TALLEST_HUNG:
        return False
    return any(
        value.slug in HANGING_KINDS
        for row in detail.attributes
        if row.attribute.slug == KIND_SLUG
        for value in row.values
    )


def get_stance(*, image: ProductImage) -> Stance | None:
    """Return how to lay a cut-out photo, or None when its piece cannot be found."""
    outline = get_outline(name=image.picture.smallest) if image.image else None
    if outline is None:
        return None
    return Stance(
        aspect=round(outline.aspect, 4),
        left=round(-outline.left / outline.width * 100, 2),
        top=round(-outline.top / outline.height * 100, 2),
        width=round(100 / outline.width, 2),
    )


def get_close_view(*, image: ProductImage) -> CloseView | None:
    """Return a closer look at the upper part of a piece, from its cut-out photo.

    None for a wide piece, which the whole photo shows as large already, and for a photo
    that came with fewer than CLOSE_PIXELS there: an enlarged copy adds no detail.
    """
    outline = get_outline(name=image.picture.smallest) if image.image else None
    if outline is None or outline.aspect > CLOSE_ASPECT:
        return None
    size = get_size(name=str(image.original or image.image))
    share = outline.height * min(max(1.25 * outline.aspect, 0.4), 0.55)
    if size is None or size[1] * share < CLOSE_PIXELS:
        return None
    width = outline.width * (1 + 2 * CLOSE_MARGIN)
    left = outline.left - outline.width * CLOSE_MARGIN
    top = outline.top - share * CLOSE_MARGIN
    photo_aspect = outline.aspect * outline.height / outline.width
    return CloseView(
        aspect=round(width * photo_aspect / share, 4),
        left=round(-left / width * 100, 2),
        top=round(-top / share * 100, 2),
        width=round(100 / width, 2),
    )


def shows_height(*, variant: ProductVariant, stance: Stance) -> bool:
    """Return whether the photo of a piece shows its height from foot to top.

    A piece whose height is the least of its sizes may lie flat, photographed from
    above. Its photo then shows it far smaller at that height than it is.
    """
    if not variant.height_mm:
        return False
    others = [size for size in (variant.width_mm, variant.depth_mm) if size]
    if not others or variant.height_mm >= min(others):
        return True
    shown = variant.height_mm * max(stance.aspect, 1)
    return shown >= max(others) * LYING_RATIO


def get_ruler(*, variant: ProductVariant) -> Ruler | None:
    """Return a ruler as tall as a piece, or None for a piece without a height."""
    if not variant.height_mm:
        return None
    height = variant.height_mm / 10
    step = next((step for step in (5, 10, 20, 50) if height <= step * 8), 100)
    top = ceil(height * HEADROOM / step) * step
    return Ruler(
        height=height,
        step=step,
        top=top,
        figures=[
            mark
            for mark in range(0, top + 1, step)
            if abs(mark - height) >= top * MARK_CLEARANCE
        ],
    )


def get_size_drawing(
    *, variant: ProductVariant, stance: Stance, hangs: bool
) -> SizeDrawing | None:
    """Draw a piece beside things that are about as tall, or None without a height.

    Args:
        stance: How the cut-out photo is laid; its aspect gives the width.
        hangs: Whether the piece hangs. One taller than SMALL_HEIGHT then hangs at eye
            level.
    """
    if not variant.height_mm:
        return None
    height = variant.height_mm / 10
    if height <= SMALL_HEIGHT:
        things = [BOTTLE, MUG]
    elif height <= MIDDLE_HEIGHT and not hangs:
        things = [CHAIR]
    else:
        things = [DOOR, CHAIR]
    bottom = 0.0
    is_hung = hangs and height > SMALL_HEIGHT
    if is_hung:
        bottom = round(max(EYE_LEVEL - height / 2, 0), 1)
    width = round(height * stance.aspect, 1)
    return SizeDrawing(
        things=things,
        width=width,
        height=height,
        bottom=bottom,
        top=max(bottom + height, *(thing.height for thing in things)),
        span=round(width + sum(thing.width for thing in things), 1),
        eye_level=EYE_LEVEL if is_hung else None,
    )
