import re
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from functools import reduce
from itertools import pairwise
from math import ceil, floor, inf, isfinite
from operator import or_

from django.conf import settings
from django.db.models import Q

PRICE_KEY = "price"
SIZE_KEY = "size"
RANGE_KEYS = (PRICE_KEY, SIZE_KEY)
CURRENCY_SIGN = {"EUR": "€"}.get(settings.STORE_CURRENCY, f"{settings.STORE_CURRENCY} ")
PRICE_STEPS = (25, 50, 100, 200, 500, 1000, 2000, 5000)
PRICES_BETWEEN = (150, 300, 75, 750, 1500, 3000)
MOST_PRICE_STEPS = 6
SIZE_STEPS = (20, 30, 50, 80, 150)
SIZES_BETWEEN = {0: 10, 20: 25, 30: 40, 50: 65, 80: 100, 150: 200}
STEP_MIN_PIECES = 3
STEP_MIN_SHARE = 0.08
PRICE_MAX_SHARE = 0.4
SIZE_MAX_SHARE = 0.6
LARGEST_END = 999_999
MAX_TYPED = 50
SPAN = re.compile(r"([0-9]{1,6})-([0-9]{0,6})")
THOUSANDS = re.compile(r"(?<=[0-9])[\s.,](?=[0-9]{3}(?![0-9]))")
AMOUNT = re.compile(r"[0-9]+(?:[.,][0-9]+)?")


@dataclass(frozen=True, slots=True)
class Span:
    """The prices in euros or the sizes in cm from low to high, both ends included.

    high is None where there is no upper end.
    """

    low: int
    high: int | None

    @property
    def option(self) -> str:
        """Return the range as an address writes it: "200-500", or "500-" and up."""
        return f"{self.low}-{'' if self.high is None else self.high}"


def read_span(*, option: str) -> Span | None:
    """Return the range that an address writes, or None when it is not one."""
    match = SPAN.fullmatch(option)
    if match is None:
        return None
    low, high = int(match[1]), int(match[2]) if match[2] else None
    if high is None:
        return Span(low=low, high=None) if low else None
    return Span(low=low, high=high) if high and low <= high else None


def get_option(*, low: float | None, high: float | None) -> str:
    """Return the range between two amounts as an address writes it.

    Its ends are whole numbers, so that everything between the amounts stays in it, and
    exchanged when they stand in the wrong order. None and 0 are no end; "" without any.
    """
    ends = [min(end or 0, LARGEST_END) for end in (low, high)]
    if ends[1] and ends[0] > ends[1]:
        ends.reverse()
    start, end = floor(ends[0]), ceil(ends[1])
    return Span(low=start, high=end or None).option if start or end else ""


def read_typed(*, low: str, high: str) -> str:
    """Return what somebody wrote for the lowest and the highest amount as a range.

    "1,500", "1.500" and "1 500" are all fifteen hundred, and "100-200" in one of the
    two is both ends.

    Returns:
        The range as an address writes it, or "" without an amount.
    """
    fields = [_read_amounts(text) for text in (low, high)]
    both = next((amounts for amounts in fields if len(amounts) > 1), None)
    if both is not None:
        return get_option(low=both[0], high=both[1])
    lowest, highest = (amounts[0] if amounts else None for amounts in fields)
    return get_option(low=lowest, high=highest)


def get_overlap(*, options: Iterable[str]) -> str:
    """Return the range that lies in every one of options, or "" when none does."""
    spans = [span for option in options if (span := read_span(option=option))]
    low = max((span.low for span in spans), default=0)
    high = min((span.high for span in spans if span.high is not None), default=None)
    return Span(low=low, high=high).option if high is None or low <= high else ""


def get_price_label(*, low: int, high: int | None) -> str:
    """Return the words for the prices from low to high."""
    if high is None:
        return f"Over {CURRENCY_SIGN}{low:,}"
    if not low:
        return f"Up to {CURRENCY_SIGN}{high:,}"
    return f"{CURRENCY_SIGN}{low:,} to {CURRENCY_SIGN}{high:,}"


def get_size_label(*, low: int, high: int | None) -> str:
    """Return the words for the sizes from low to high, in cm."""
    if high is None:
        return f"{low:,} cm or more"
    return f"{low:,} to {high:,} cm" if low else f"Up to {high:,} cm"


def get_span_label(*, key: str, span: Span) -> str:
    """Return the words for a range of the filter Price or Size."""
    get_label = get_price_label if key == PRICE_KEY else get_size_label
    return get_label(low=span.low, high=span.high)


def get_bounds(*, key: str, span: Span) -> tuple[int, float]:
    """Return the ends of a range in the unit of its field: euros or millimetres.

    A size counts in the whole centimetres of get_centimetres, which rounds a half to
    the even number: 195 mm is a piece of 20 cm, and 205 mm as well. The upper end is
    infinite where the range has none.
    """
    if key == PRICE_KEY:
        return span.low, inf if span.high is None else span.high
    low = span.low * 10 - 5 + span.low % 2 if span.low else 0
    high = inf if span.high is None else span.high * 10 + 5 - span.high % 2
    return low, high


def get_spans_condition(*, key: str, spans: Iterable[Span]) -> Q:
    """Return the condition for a price or a size that lies in one of the ranges."""
    field = "min_price" if key == PRICE_KEY else "size_mm"
    conditions = []
    for span in spans:
        low, high = get_bounds(key=key, span=span)
        condition = Q(**{f"{field}__gte": low})
        if isfinite(high):
            condition &= Q(**{f"{field}__lte": high})
        conditions.append(condition)
    return reduce(or_, conditions, Q(pk__in=[]))


def list_price_spans(*, prices: Iterable[Decimal]) -> list[Span]:
    """Return the prices worth choosing from in a list: up to a step, or over the last.

    The steps are the same on every page, and a list shows those that divide it. One
    stays when it takes in STEP_MIN_SHARE of the pieces that the step before it does
    not, and leaves as many over it. Where more than PRICE_MAX_SHARE lie between two
    steps, one of PRICES_BETWEEN parts them. Of more than MOST_PRICE_STEPS those that
    take in the fewest pieces leave.
    """
    ordered = sorted(prices)
    total = len(ordered)
    least = max(STEP_MIN_PIECES, STEP_MIN_SHARE * total)

    def under(step: int) -> int:
        return bisect_right(ordered, step) if step else 0

    steps: list[int] = []
    for step in PRICE_STEPS:
        taken = under(step) - under(steps[-1] if steps else 0)
        if taken >= least and total - under(step) >= least:
            steps.append(step)
    for step in PRICES_BETWEEN:
        below = max((row for row in steps if row < step), default=0)
        above = min((row for row in steps if row > step), default=None)
        left = under(step) - under(below)
        right = (total if above is None else under(above)) - under(step)
        if left + right > PRICE_MAX_SHARE * total and min(left, right) >= least:
            steps = sorted([*steps, step])
    while len(steps) > MOST_PRICE_STEPS:
        taken_in = {
            high: under(high) - under(low) for low, high in pairwise([0, *steps])
        }
        steps.remove(min(steps[:-1], key=lambda step: taken_in[step]))
    spans = [Span(low=0, high=step) for step in steps]
    return [*spans, Span(low=steps[-1], high=None)] if steps else []


def list_size_spans(*, sizes: Iterable[int]) -> list[Span]:
    """Return the sizes worth choosing from in a list, one after the other.

    The steps are the same on every page, and one stays while STEP_MIN_PIECES are
    smaller and as many larger. A range that holds more than SIZE_MAX_SHARE of the list
    is cut in two, as it would divide nothing.

    Args:
        sizes: The longest sides in millimetres.
    """
    ordered = sorted(get_centimetres(size_mm=size) for size in sizes)
    steps = set(SIZE_STEPS)
    for low, high in pairwise([0, *SIZE_STEPS, LARGEST_END]):
        inside = bisect_left(ordered, high) - bisect_left(ordered, low)
        if inside > SIZE_MAX_SHARE * len(ordered):
            steps.add(SIZES_BETWEEN[low])
    kept = [
        step
        for step in sorted(steps)
        if bisect_left(ordered, step) >= STEP_MIN_PIECES
        and len(ordered) - bisect_right(ordered, step) >= STEP_MIN_PIECES
    ]
    if not kept:
        return []
    spans = [Span(low=low, high=high) for low, high in pairwise([0, *kept])]
    return [*spans, Span(low=kept[-1], high=None)]


def list_sizes_around(*, size_cm: float) -> list[Span]:
    """Return the ranges between SIZE_STEPS that hold a size, two of them on a step."""
    lows, highs = (0, *SIZE_STEPS), (*SIZE_STEPS, None)
    return [
        Span(low=low, high=high)
        for low, high in zip(lows, highs, strict=True)
        if low <= size_cm and (high is None or size_cm <= high)
    ]


def get_centimetres(*, size_mm: int) -> int:
    """Return a size in the whole centimetres that stand on the card of a piece."""
    return round(size_mm / 10)


def _read_amounts(text: str) -> list[float]:
    """Return the amounts in the first MAX_TYPED characters of a text."""
    found = AMOUNT.findall(THOUSANDS.sub("", text[:MAX_TYPED]))
    return [float(amount.replace(",", ".")) for amount in found]
