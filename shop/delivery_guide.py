from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

from common.countries import country_name
from shipping.selectors import (
    HANDLING_DAYS,
    DeliveryDestination,
    DeliveryEstimate,
    add_working_days,
    estimate_delivery,
    get_delivery_choices,
    list_delivery_destinations,
    list_rate_weight_limits,
)

OVER = "over"
FALLBACK_COUNTRY = "DE"
SHARED_PIECES = 3
LIGHTEST_HEIGHT = 30
HEAVIEST_HEIGHT = 60


@dataclass(frozen=True, slots=True)
class WeightBand:
    """A range of parcel weights to choose from.

    value is what the form sends: the limit in grams, or OVER. words and kilograms are
    its label, such as "Up to" and 20, and height is that of its drawn parcel.
    """

    value: str
    words: str
    kilograms: int
    height: int


@dataclass(frozen=True, slots=True)
class DeliveryRow:
    """What a parcel costs to one country, by weight, and the working days it takes.

    prices follows the bands and holds None where the country has no rate. The days
    count from the payment, so they include HANDLING_DAYS.
    """

    country: str
    name: str
    prices: list[Decimal | None]
    min_days: int
    max_days: int


@dataclass(frozen=True, slots=True)
class DeliveryGuide:
    """What the delivery page tells for one country and one weight.

    estimate is None when that parcel has no price in the shop, and journey, the
    lightest parcel to the country, when no parcel has. together and apart are what
    SHARED_PIECES light pieces cost in one order and in as many, to shared_country,
    which is the country picked unless it has no price.
    """

    bands: list[WeightBand]
    weight: str
    country: str
    country_name: str
    rows: list[DeliveryRow]
    asked: dict[str, str]
    estimate: DeliveryEstimate | None
    journey: DeliveryEstimate | None
    transit: tuple[int, int] | None
    today: date
    leaves: tuple[date, date]
    together: Decimal | None
    apart: Decimal | None
    shared_country: str


def get_delivery_guide(*, country: str, weight: str) -> DeliveryGuide:
    """Return the delivery page's prices and dates.

    Args:
        country: Two-letter code; one the shop does not deliver to gives Germany.
        weight: Value of a band; an unknown one gives the lightest.
    """
    limits = list_rate_weight_limits()
    bands = _list_bands(limits=limits)
    choices = get_delivery_choices()
    by_limit = [
        {
            place.country: place
            for place in list_delivery_destinations(weight_grams=limit)
        }
        for limit in limits
    ]
    places = {place.country: place for place in choices.priced}
    if country not in places and country not in choices.asked:
        country = FALLBACK_COUNTRY
    if weight not in {band.value for band in bands}:
        weight = bands[0].value if bands else OVER
    parcels = {
        str(limit): found[country]
        for limit, found in zip(limits, by_limit, strict=True)
        if country in found
    }
    lightest = next(iter(parcels.values()), None)
    chosen = parcels.get(weight)
    shared = country if lightest else FALLBACK_COUNTRY
    shared_place = by_limit[0].get(shared) if by_limit else None
    today = timezone.localdate()
    return DeliveryGuide(
        bands=bands,
        weight=weight,
        country=country,
        country_name=_with_article(country),
        rows=[
            DeliveryRow(
                country=code,
                name=place.name,
                prices=[
                    found[code].price if code in found else None for found in by_limit
                ],
                min_days=HANDLING_DAYS[0] + place.min_delivery_days,
                max_days=HANDLING_DAYS[1] + place.max_delivery_days,
            )
            for code, place in places.items()
        ],
        asked=choices.asked,
        estimate=_estimate(chosen),
        journey=_estimate(lightest),
        transit=(
            (lightest.min_delivery_days, lightest.max_delivery_days)
            if lightest
            else None
        ),
        today=today,
        leaves=(
            add_working_days(today, HANDLING_DAYS[0]),
            add_working_days(today, HANDLING_DAYS[1]),
        ),
        together=shared_place.price if shared_place else None,
        apart=shared_place.price * SHARED_PIECES if shared_place else None,
        shared_country=_with_article(shared),
    )


def get_rates_sentence() -> str:
    """Return what a parcel costs across all countries, and its days, in words.

    Empty when the shop has no rates.
    """
    bands = _list_bands(limits=(limits := list_rate_weight_limits()))
    costs = []
    days: list[int] = []
    for band, limit in zip(bands, limits, strict=False):
        places = list_delivery_destinations(weight_grams=limit)
        if not places:
            continue
        prices = [place.price for place in places]
        least, most = (f"{price:.2f}".removesuffix(".00") for price in _ends(prices))
        costs.append(
            f"{band.words.lower()} {band.kilograms} kg costs {least} to {most} "
            f"{settings.STORE_CURRENCY}"
        )
        days += [HANDLING_DAYS[0] + place.min_delivery_days for place in places]
        days += [HANDLING_DAYS[1] + place.max_delivery_days for place in places]
    if not costs:
        return ""
    first, last = _ends(days)
    return (
        f"Depending on the country, a parcel of {', and one of '.join(costs)}, VAT "
        f"included. It arrives {first} to {last} working days after you pay."
    )


def _ends[Number: (int, Decimal)](values: list[Number]) -> tuple[Number, Number]:
    """Return the lowest and the highest value."""
    return min(values), max(values)


def _estimate(place: DeliveryDestination | None) -> DeliveryEstimate | None:
    """Return when a parcel ordered today arrives; None without a rate."""
    if place is None:
        return None
    return estimate_delivery(
        country=place.country,
        price=place.price,
        min_delivery_days=place.min_delivery_days,
        max_delivery_days=place.max_delivery_days,
    )


def _list_bands(*, limits: list[int]) -> list[WeightBand]:
    """Return a band up to each limit, in grams, and one over the last."""
    if not limits:
        return []
    kilograms = [limit // 1000 for limit in limits]
    step = (HEAVIEST_HEIGHT - LIGHTEST_HEIGHT) / len(limits)
    bands = [
        WeightBand(
            value=str(limit),
            words=f"{kilograms[place - 1]} to" if place else "Up to",
            kilograms=kilograms[place],
            height=round(LIGHTEST_HEIGHT + step * place),
        )
        for place, limit in enumerate(limits)
    ]
    return [
        *bands,
        WeightBand(
            value=OVER, words="Over", kilograms=kilograms[-1], height=HEAVIEST_HEIGHT
        ),
    ]


def _with_article(code: str) -> str:
    """Return a country's name as it stands in a sentence."""
    name = country_name(code)
    return f"the {name}" if code == "NL" else name
