import re
from collections.abc import Mapping, Sequence

from discovery.selectors.ranges import (
    PRICE_KEY,
    SIZE_KEY,
    Span,
    get_option,
    get_span_label,
    list_sizes_around,
    read_span,
    read_typed,
)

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
    "€50-100". Without a price in € an upper limit is one: "horse under 200".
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


def name_measures(*, measures: Mapping[str, Sequence[str]]) -> list[str]:
    """Return the words for the price and the size that measures set as filters.

    Sizes that follow one another are one: "30 to 80 cm".
    """
    names = []
    for key in (PRICE_KEY, SIZE_KEY):
        spans = [read_span(option=option) for option in measures.get(key, ())]
        ranges = [span for span in spans if span is not None]
        if ranges:
            highs = [span.high for span in ranges if span.high is not None]
            whole = Span(
                low=min(span.low for span in ranges),
                high=max(highs) if len(highs) == len(ranges) else None,
            )
            names.append(get_span_label(key=key, span=whole))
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
    """Return the prices for a match of PRICE, or "" for one that limits nothing.

    An amount alone is the most that somebody wants to spend: a €100 horse costs up to
    €100.
    """
    if _is_above(match=match):
        return read_typed(low=match["ends"], high="")
    return read_typed(low="", high=match["ends"])


def _size_options(*, match: re.Match[str]) -> list[str]:
    """Return the sizes for a match of SIZE, none for one that limits nothing.

    A length alone stands for those around it, as few pieces are that long to the
    centimetre. Of 100 x 70 cm the longest side counts, as in the filter.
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
        option = get_option(low=low, high=high)
    elif _is_above(match=match):
        option = get_option(low=high, high=None)
    elif match["below"] or match["less"]:
        option = get_option(low=None, high=high)
    else:
        return [span.option for span in list_sizes_around(size_cm=high)]
    return [option] if option else []


def _is_above(*, match: re.Match[str]) -> bool:
    """Return whether a number is a lower limit, as in over 50 cm and €100 or more."""
    return bool(match["above"] or match["more"])
