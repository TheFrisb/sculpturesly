import re

from django import template
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from catalog.models import Product
from catalog.templatetags.pieces import (
    centimetres,
    dimensions,
    kilograms,
    names,
    specs,
    variant_specs,
)
from common.money import format_money
from common.search import search_words
from common.templatetags.formats import money, without_article
from shipping.selectors import DeliveryEstimate

register = template.Library()
WORD_RUNS = re.compile(r"([^\W_]+)")
for shared in (
    money,
    without_article,
    centimetres,
    kilograms,
    specs,
    variant_specs,
    dimensions,
    names,
):
    register.filter(shared)


@register.filter
def accent(text: str) -> SafeString:
    """Escape text and turn each *starred* run of words into an em element."""
    return mark_safe(re.sub(r"\*(.+?)\*", r"<em>\1</em>", escape(text)))


@register.filter
def highlight(text: str, query: str) -> SafeString:
    """Escape text and mark where its words start the way the query's words do.

    The shared start is marked both ways: "her" marks the start of "Heron", and
    "fountains" marks all of "Fountain". One-letter query words mark nothing.
    """
    words = [word for word in search_words(query) if len(word) > 1]
    runs = WORD_RUNS.split(text)
    for index in range(1, len(runs), 2):
        run = runs[index]
        length = max((_shared_start(run.lower(), word) for word in words), default=0)
        runs[index] = (
            f"<mark>{escape(run[:length])}</mark>{escape(run[length:])}"
            if length
            else escape(run)
        )
    for index in range(0, len(runs), 2):
        runs[index] = escape(runs[index])
    return mark_safe("".join(runs))


@register.filter
def price(product: Product) -> str:
    """Format a list_products row's price, as "From 120.00 EUR" when sizes differ."""
    lowest = getattr(product, "min_price", None)
    if lowest is None:
        return ""
    highest = getattr(product, "max_price", None)
    amount = format_money(lowest)
    return f"From {amount}" if highest not in (None, lowest) else amount


@register.filter
def arrival(estimate: DeliveryEstimate) -> str:
    """Write a delivery's arrival days as "18–24 Dec", or "29 Dec – 4 Jan"."""
    earliest, latest = estimate.earliest, estimate.latest
    if earliest == latest:
        return f"{latest.day} {latest:%b}"
    if (earliest.year, earliest.month) == (latest.year, latest.month):
        return f"{earliest.day}–{latest.day} {latest:%b}"
    return f"{earliest.day} {earliest:%b} – {latest.day} {latest:%b}"


def _shared_start(run: str, word: str) -> int:
    """Return how much of run to mark: word's length, or all of a 3+ letter run."""
    if run.startswith(word):
        return len(word)
    return len(run) if len(run) > 2 and word.startswith(run) else 0
