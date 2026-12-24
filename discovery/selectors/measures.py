import re
from collections.abc import Mapping, Sequence
from math import inf

from discovery.selectors.filters import (
    PRICE_CAPS,
    PRICE_KEY,
    PRICE_STEPS,
    SIZE_KEY,
    SIZE_STEPS,
    get_price_label,
    get_size_label,
)

SIZES = {
    f"{low}-{high or ''}": (low, inf if high is None else high)
    for low, high in SIZE_STEPS
}
BELOW = (
    r"under|below|until|up to|at most|max(?:imum|\.)?|<"
    r"|(?:no more|less|smaller|shorter|cheaper) than"
)
ABOVE = (
    r"over|above|from|at least|min(?:imum|\.)?|>"
    r"|(?:more|larger|bigger|taller|higher) than"
)
BEFORE = (
    rf"(?<!\w)(?:(?:(?P<below>{BELOW})|(?P<above>{ABOVE})"
    r"|between|around|about|approx\.?|ca\.?) ?)?"
)
AFTER = (
    r"(?:(?P<less> or (?:less|under|below|smaller|shorter|cheaper)\b)"
    r"|(?P<more>\+| and up\b| or (?:more|over|above|larger|bigger|taller)\b))?"
)
EURO = r"(?:€|eur(?:os?)?(?![a-z]))"
AMOUNT = r"(?:\d{1,3}(?:[., ]\d{3})+|\d+)(?:[.,]\d{1,2})?(?![.,]?\d)"
PRICE_END = rf"(?:{EURO} ?)?{AMOUNT}(?: ?{EURO})?"
PRICE = re.compile(
    rf"{BEFORE}(?P<ends>{PRICE_END}(?: ?(?:-|–|to|and) ?{PRICE_END})?){AFTER}",
    re.IGNORECASE,
)
UNIT = r"(?:cm|m|centimet(?:er|re)s?|met(?:er|re)s?)(?![a-z])"
OTHER_UNIT = r" ?(?:mm|inch(?:es)?|ft|feet|foot|kg|kilos?|g|grams?|x|×|by)(?![a-z])"
LENGTH = r"\d+(?:[.,]\d+)?"
SIZE_END = rf"{LENGTH}(?: ?{UNIT})?"
SIZE = re.compile(
    rf"{BEFORE}(?P<ends>{SIZE_END}(?: ?(?:-|–|to|and|x|×|by) ?{SIZE_END}){{0,2}})"
    rf"(?: (?:high|tall|wide|long|big))?{AFTER}",
    re.IGNORECASE,
)


def read_measures(*, query: str) -> tuple[dict[str, list[str]], str]:
    """Return the filters that the numbers of a search set, and the words left.

    A number counts with € or cm beside it, or with one at the other end of a range:
    "€50-100". Without a price in € an upper limit is one: "horse under 200". One that
    no choice fits, such as over €200, sets none and is left out.
    """
    measures = {}
    price = _find(pattern=PRICE, unit=EURO, query=query)
    if price:
        query = _leave_out(match=price, query=query)
    if size := _find(pattern=SIZE, unit=UNIT, query=query):
        if options := _size_options(match=size):
            measures[SIZE_KEY] = options
        query = _leave_out(match=size, query=query)
    if price is None and (price := _find_limit(query=query)):
        query = _leave_out(match=price, query=query)
    if price and (option := _price_option(match=price)):
        measures[PRICE_KEY] = [option]
    return measures, " ".join(query.split())


def list_sizes(*, from_cm: float | None, below_cm: float | None) -> list[str]:
    """Return the choices of the filter Size that lie between two lengths in cm.

    One that only partly does counts when its middle does: over 1 m also takes 80 to
    150 cm, and below 1 m does not.
    """
    return [
        option
        for option, (low, high) in SIZES.items()
        if (from_cm or 0) <= (low + high) / 2
        and (below_cm is None or (low + high) / 2 <= below_cm)
    ]


def name_measures(*, measures: Mapping[str, Sequence[str]]) -> list[str]:
    """Return the words for the price and the size that measures set as filters.

    Sizes that follow one another are one: "30 to 80 cm".
    """
    names = []
    for key, get_label in ((PRICE_KEY, get_price_label), (SIZE_KEY, get_size_label)):
        ranges = [option.split("-") for option in measures.get(key, ())]
        if ranges:
            ends = [int(high) for _, high in ranges if high]
            names.append(
                get_label(
                    low=min(int(low) for low, _ in ranges),
                    high=max(ends) if len(ends) == len(ranges) else None,
                )
            )
    return names


def _find(*, pattern: re.Pattern[str], unit: str, query: str) -> re.Match[str] | None:
    """Return the first number or range of query that has the unit, or None."""
    return next(
        (
            match
            for match in pattern.finditer(query)
            if re.search(unit, match["ends"], re.IGNORECASE)
        ),
        None,
    )


def _find_limit(*, query: str) -> re.Match[str] | None:
    """Return the first number of query that is an upper limit without a unit, or None.

    The words for a limit are those of BELOW, as in under 200, and "or less" after it.
    """
    return next(
        (
            match
            for match in PRICE.finditer(query)
            if (match["below"] or match["less"])
            and not re.match(OTHER_UNIT, query[match.end() :], re.IGNORECASE)
        ),
        None,
    )


def _leave_out(*, match: re.Match[str], query: str) -> str:
    """Return query without the words of match."""
    return f"{query[: match.start()]} {query[match.end() :]}"


def _price_option(*, match: re.Match[str]) -> str:
    """Return the price to choose for a match of PRICE, or "" when none fits.

    A lower limit and a range take the step that holds them. An upper limit, an amount
    alone and any other range take the smallest choice that holds every piece up to it.
    """
    amounts = [
        int(re.sub(r"\D", "", re.sub(r"[.,]\d{1,2}$", "", amount)))
        for amount in re.findall(AMOUNT, match["ends"])
    ]
    low, high = min(amounts), max(amounts)
    is_above = len(amounts) == 1 and _is_above(match=match)
    steps = [
        f"{start}-{end or ''}"
        for start, end in PRICE_STEPS
        if start <= low and (end is None or high <= end)
    ]
    if steps and (is_above or low < high):
        return steps[-1]
    cap = next((cap for cap in PRICE_CAPS if high <= cap), None)
    return f"0-{cap}" if cap and not is_above else ""


def _size_options(*, match: re.Match[str]) -> list[str]:
    """Return the sizes to choose for a match of SIZE.

    A range takes every size that shares a part with it, and a length on the edge of
    two sizes both of them. Of 100 x 70 cm the longest side counts, as in the filter.
    """
    ends = re.findall(rf"({LENGTH})(?: ?({UNIT}))?", match["ends"], re.IGNORECASE)
    usual = next(unit for _, unit in reversed(ends) if unit)
    lengths = [
        float(number.replace(",", "."))
        * (100 if (unit or usual).lower().startswith("m") else 1)
        for number, unit in ends
    ]
    low, high = min(lengths), max(lengths)
    if low < high and not re.search(r"x|×|by", match["ends"], re.IGNORECASE):
        return [
            name for name, (start, end) in SIZES.items() if start < high and low < end
        ]
    if _is_above(match=match):
        return list_sizes(from_cm=high, below_cm=None)
    if match["below"] or match["less"]:
        return list_sizes(from_cm=None, below_cm=high)
    return [name for name, (start, end) in SIZES.items() if start <= high <= end]


def _is_above(*, match: re.Match[str]) -> bool:
    """Return whether a number is a lower limit, as in over 50 cm and €100 or more."""
    return bool(match["above"] or match["more"])
