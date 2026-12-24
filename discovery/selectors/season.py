from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class Season:
    """What comes first on the home page and in Gifts during a part of the year.

    Every page is named by its slug. entries lead the tiles of the home page, pages are
    the links over these tiles, and gifts lead the index page Gifts.
    """

    entries: tuple[str, ...]
    pages: tuple[str, ...]
    gifts: tuple[str, ...] = ()


WINTER = Season(
    entries=("lighting", "home-accessories"),
    pages=("lamps", "candle-holders", "vases-bowls-pots"),
)
VALENTINE = Season(
    entries=("gifts", "lighting", "home-accessories"),
    pages=("gifts-for-a-couple", "lamps", "candle-holders"),
    gifts=("gifts-for-a-couple",),
)
SPRING = Season(entries=("garden",), pages=("fountains", "planters-urns", "bird-baths"))
SUMMER = Season(
    entries=("garden", "bronze", "gifts"),
    pages=("garden-terrace", "garden-statues", "gifts-for-a-couple"),
    gifts=("gifts-for-a-couple",),
)
AUTUMN = Season(
    entries=("lighting", "curiosities"),
    pages=("lanterns", "skulls-devils", "candle-holders"),
)
GIFTS = Season(
    entries=("gifts",),
    pages=("gifts-under-50", "gifts-50-to-100", "gifts-100-to-200"),
)
SEASONS = (
    ((1, 1), WINTER),
    ((2, 1), VALENTINE),
    ((2, 15), WINTER),
    ((3, 1), SPRING),
    ((7, 1), SUMMER),
    ((10, 1), AUTUMN),
    ((11, 1), GIFTS),
)


def get_season(*, today: date) -> Season:
    """Return what comes first on a day of the year.

    SEASONS names the month and the day on which each part of the year begins.
    """
    return next(
        season
        for start, season in reversed(SEASONS)
        if start <= (today.month, today.day)
    )
