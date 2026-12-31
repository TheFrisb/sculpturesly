from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class Season:
    """What comes first on the home page and in Gifts during a part of the year.

    Every page is named by its slug. entries lead the themes of the home page, pages are
    the links under them after the words of lead, and gifts lead the index page Gifts.
    """

    lead: str
    entries: tuple[str, ...]
    pages: tuple[str, ...]
    gifts: tuple[str, ...] = ()


WINTER = Season(
    lead="For dark evenings",
    entries=("lighting", "home-accessories"),
    pages=("lamps", "candle-holders-candelabra", "vases-bowls-pots"),
)
VALENTINE = Season(
    lead="For Valentine's Day",
    entries=("gifts", "lighting", "home-accessories"),
    pages=("gifts-for-a-couple", "lamps", "candle-holders-candelabra"),
    gifts=("gifts-for-a-couple",),
)
SPRING = Season(
    lead="For the garden in spring",
    entries=("garden",),
    pages=("fountains", "planters-plant-stands", "bird-baths-feeders-cages"),
)
SUMMER = Season(
    lead="For the summer",
    entries=("garden", "bronze", "gifts"),
    pages=("garden-terrace", "garden-statues", "gifts-for-a-couple"),
    gifts=("gifts-for-a-couple",),
)
AUTUMN = Season(
    lead="For autumn evenings",
    entries=("lighting", "curiosities"),
    pages=("lanterns", "gothic-home-decor", "candle-holders-candelabra"),
)
GIFTS = Season(
    lead="Looking for a gift?",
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
