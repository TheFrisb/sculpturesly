from dataclasses import dataclass
from math import ceil

FLOOR = 170
LEFT = 30
WIDTH = 194
AXIS_UNITS = 160
AXIS_CENTIMETRES = 160
GAP = 16
CHAIR_WIDTH = 43
CHAIR_HEIGHT = 90
CONSOLE_WIDTH = 76
CONSOLE_HEIGHT = 80
SLACK = 1.15
HEADROOM = 1.05
STROKE = 0.8
RULE_SHARE = 0.4
RULE_MINIMUM = 6
RULE_MAXIMUM = 24


@dataclass(frozen=True, slots=True)
class ScaleMark:
    """One horizontal rule of the drawing and the height it marks."""

    y: float
    label: str


@dataclass(frozen=True, slots=True)
class ScaleFigure:
    """The piece at one spot: the box its photo fits in, its top rule and label."""

    x: float
    y: float
    width: float
    height: float
    centre: float
    rule_start: float
    rule_end: float
    label: str


@dataclass(frozen=True, slots=True)
class ScaleDrawing:
    """Geometry of the "How big is it?" drawing, in units of its 242 by 186 view box.

    The chair and the console are drawn in centimetres from their left foot and
    scaled by factor, the units per centimetre; stroke is the line width that keeps
    their lines as thick as the rest. console, console_centre and raised are None
    for a piece too tall or too wide to stand on the console.
    """

    marks: list[ScaleMark]
    factor: float
    stroke: float
    chair: float
    chair_centre: float
    piece: ScaleFigure
    console: float | None
    console_centre: float | None
    raised: ScaleFigure | None


def get_scale_drawing(
    *, height_mm: int | None, width_mm: int | None, depth_mm: int | None
) -> ScaleDrawing | None:
    """Lay out a piece beside a dining chair and, when it fits, on a console table.

    Use in the product view and draw the result with shop/partials/scale_drawing.html.
    The axis reaches 160 cm and grows for a taller piece; a wide piece shrinks the
    whole drawing so that everything still fits.

    Args:
        height_mm: Height of the piece.
        width_mm: Width of the piece, if known.
        depth_mm: Depth of the piece, if known; the photo shows the longer of the
            two, and half the height stands in when both are unknown.

    Returns:
        The drawing, or None for a piece without a height.
    """
    if not height_mm:
        return None
    height = height_mm / 10
    sides = [side / 10 for side in (width_mm, depth_mm) if side]
    width = (max(sides) if sides else height / 2) * SLACK
    is_raised = height <= CONSOLE_HEIGHT and width <= CONSOLE_WIDTH
    tallest = max(CHAIR_HEIGHT, height + (CONSOLE_HEIGHT if is_raised else 0))
    span = CHAIR_WIDTH + width + (CONSOLE_WIDTH if is_raised else 0)
    gaps = GAP * (2 if is_raised else 1)
    factor = min(
        AXIS_UNITS / max(AXIS_CENTIMETRES, _axis_top(tallest * HEADROOM)),
        (WIDTH - gaps) / span,
    )
    top = AXIS_UNITS / factor
    step = 20 if top <= 200 else 50 if top <= 500 else 100
    values = range(step, int(top) + 1, step)
    chair = LEFT + (WIDTH - span * factor - gaps) / 2
    piece_x = chair + CHAIR_WIDTH * factor + GAP
    console = piece_x + width * factor + GAP if is_raised else None
    console_centre = None
    raised = None
    if console is not None:
        console_centre = console + CONSOLE_WIDTH * factor / 2
        raised = _figure(
            x=console_centre - width * factor / 2,
            base=FLOOR - CONSOLE_HEIGHT * factor,
            width=width * factor,
            height=height * factor,
            label=f"{round(height + CONSOLE_HEIGHT)} cm",
        )
    return ScaleDrawing(
        marks=[
            ScaleMark(
                y=round(FLOOR - value * factor, 1),
                label=f"{value} cm" if value == values[-1] else str(value),
            )
            for value in values
        ],
        factor=round(factor, 4),
        stroke=round(STROKE / factor, 2),
        chair=round(chair, 1),
        chair_centre=round(chair + CHAIR_WIDTH * factor / 2, 1),
        piece=_figure(
            x=piece_x,
            base=FLOOR,
            width=width * factor,
            height=height * factor,
            label=f"{round(height)} cm",
        ),
        console=None if console is None else round(console, 1),
        console_centre=None if console_centre is None else round(console_centre, 1),
        raised=raised,
    )


def _axis_top(centimetres: float) -> int:
    """Round up to a height the axis can end on: steps of 20, 50 or 100."""
    top = 0
    for step in (20, 50, 100):
        top = ceil(centimetres / step) * step
        if top <= step * 10:
            break
    return top


def _figure(
    *, x: float, base: float, width: float, height: float, label: str
) -> ScaleFigure:
    """Place the piece's box with its foot on base, rounded for the drawing."""
    centre = x + width / 2
    reach = min(max(width * RULE_SHARE, RULE_MINIMUM), RULE_MAXIMUM)
    return ScaleFigure(
        x=round(x, 1),
        y=round(base - height, 1),
        width=round(width, 1),
        height=round(height, 1),
        centre=round(centre, 1),
        rule_start=round(centre - reach, 1),
        rule_end=round(centre + reach, 1),
        label=label,
    )
