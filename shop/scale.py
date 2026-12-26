from dataclasses import dataclass

from catalog.models import ProductImage, ProductVariant
from common.images import get_outline

LYING_RATIO = 0.5
BOX_WIDTH = 210
BOX_HEIGHT = 190
DEPTH_ACROSS = 0.42
DEPTH_UP = 0.3
LABEL_LEFT = 62
LABEL_RIGHT = 52
LABEL_BELOW = 30
LABEL_GAP = 28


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
class Label:
    """A word beside a line of a drawing; anchor is the SVG text-anchor."""

    text: str
    x: float
    y: float
    anchor: str


@dataclass(frozen=True, slots=True)
class SizeOutline:
    """A box in the proportions of a piece, in the units of its SVG.

    front is the path of the face, back that of the lines behind it, empty for a piece
    without a depth. left is negative: the labels begin left of the face.
    """

    left: float
    width: float
    height: float
    front: str
    back: str
    labels: list[Label]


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


def get_size_outline(*, variant: ProductVariant) -> SizeOutline | None:
    """Draw a box from the recorded sizes, or None without a height and a width.

    The photo is left out of it, because a piece photographed at an angle is not as
    wide there as its record says.
    """
    if not variant.height_mm or not variant.width_mm:
        return None
    depth = variant.depth_mm or 0
    unit = min(
        BOX_WIDTH / (variant.width_mm + depth * DEPTH_ACROSS),
        BOX_HEIGHT / (variant.height_mm + depth * DEPTH_UP),
    )
    width = round(variant.width_mm * unit, 1)
    tall = round(variant.height_mm * unit, 1)
    across = round(depth * DEPTH_ACROSS * unit, 1)
    up = round(depth * DEPTH_UP * unit, 1)
    foot = round(up + tall, 1)
    labels = [
        Label(text="Height", x=-10, y=round(up + tall / 2 + 5, 1), anchor="end"),
        Label(text="Width", x=round(width / 2, 1), y=foot + 22, anchor="middle"),
    ]
    back = ""
    if depth:
        right = round(width + across, 1)
        edges = f"M0 {up}L{across} 0H{right}V{tall}L{width} {foot}"
        back = f"{edges}M{width} {up}L{right} 0"
        beside = max(width + across / 2 + 10, width / 2 + LABEL_GAP)
        labels.append(
            Label(
                text="Depth",
                x=round(beside, 1),
                y=round(foot - up / 2 + 14, 1),
                anchor="start",
            )
        )
    return SizeOutline(
        left=-LABEL_LEFT,
        width=round(LABEL_LEFT + width + across + LABEL_RIGHT, 1),
        height=round(foot + LABEL_BELOW, 1),
        front=f"M0 {up}H{width}V{foot}H0Z",
        back=back,
        labels=labels,
    )
