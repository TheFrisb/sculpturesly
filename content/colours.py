"""The colours of the Journal's walls, for the pictures that Python draws.

The pages take theirs from blog/assets/blog/css/topics.css and ledges.css. A test holds
the two against each other.
"""

from math import cos, radians, sin
from operator import mul

from content.models import Topic

type Colour = tuple[int, int, int]
type Shades = tuple[float, float, float]

WALLS: dict[str, Shades] = {
    Topic.Colour.GREEN: (0.54, 0.12, 160),
    Topic.Colour.BLUE: (0.555, 0.13, 250),
    Topic.Colour.YELLOW: (0.82, 0.15, 84),
    Topic.Colour.RED: (0.58, 0.2, 33),
    Topic.Colour.PINK: (0.57, 0.17, 350),
    Topic.Colour.VIOLET: (0.52, 0.16, 300),
}
DUSK: Shades = (0.16, 0.03, 40)
WALL_IN_SHADOW = 0.76
TO_CONES = (
    (1, 0.3963377774, 0.2158037573),
    (1, -0.1055613458, -0.0638541728),
    (1, -0.0894841775, -1.2914855480),
)
TO_LIGHT = (
    (4.0767416621, -3.3077115913, 0.2309699292),
    (-1.2684380046, 2.6097574011, -0.3413193965),
    (-0.0041960863, -0.7034186147, 1.7076147010),
)


def get_wall_colours(*, colour: str) -> tuple[Colour, Colour]:
    """Return the wall of a topic, and the shadow that a piece throws on it, as sRGB.

    Args:
        colour: The colour of the topic, one of Topic.Colour.
    """
    wall, dusk = _to_lab(WALLS[colour]), _to_lab(DUSK)
    share = WALL_IN_SHADOW
    shadow = [a * share + b * (1 - share) for a, b in zip(wall, dusk, strict=True)]
    return _to_rgb(wall), _to_rgb(shadow)


def _to_lab(shades: Shades) -> list[float]:
    """Return a colour given as oklch() in the space that mixes colours evenly."""
    lightness, chroma, hue = shades
    return [lightness, chroma * cos(radians(hue)), chroma * sin(radians(hue))]


def _to_rgb(lab: list[float]) -> Colour:
    cones = [sum(map(mul, row, lab)) ** 3 for row in TO_CONES]
    red, green, blue = (_to_byte(sum(map(mul, row, cones))) for row in TO_LIGHT)
    return red, green, blue


def _to_byte(light: float) -> int:
    """Return how much of a colour shines as the number that a picture file holds."""
    bent = 12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055
    return round(255 * min(1.0, max(0.0, bent)))
