import re

from django import template
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from catalog.models import Category, Product, ProductImage
from catalog.selectors import FEATURED
from catalog.templatetags.pieces import (
    centimetres,
    dimensions,
    kilograms,
    names,
    specs,
    variant_specs,
)
from common.images import Picture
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
def theme_picture(category: Category) -> Picture | None:
    """Return the photo for a theme's tile, or None when it has no piece to show.

    That is its page photo, else that of its first subcategory that has one, else
    the first photo of the piece that leads it in the Featured order.

    Args:
        category: A top-level category from the categories context, which carries
            its subcategories.
    """
    branch = (category, *category.subcategories)
    picture = next((row.picture for row in branch if row.picture), None)
    if picture is not None:
        return picture
    image = ProductImage.objects.filter(
        product__in=Product.objects.filter(
            category__in=branch, is_published=True, is_adult=False
        ).order_by(*FEATURED)[:1]
    ).first()
    return image.picture if image is not None else None


@register.filter
def accent(text: str) -> SafeString:
    """Escape text and wrap each *starred* run in an em element."""
    return mark_safe(re.sub(r"\*(.+?)\*", r"<em>\1</em>", escape(text)))


@register.filter
def highlight(text: str, query: str) -> SafeString:
    """Escape text and wrap the word starts that match the query in mark elements.

    Matches in both directions: "her" marks the start of "Heron", and "fountains"
    marks all of "Fountain". One-letter query words are ignored.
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
    """Format a list_products row's price; "From 120.00 EUR" when variants differ."""
    lowest = getattr(product, "min_price", None)
    if lowest is None:
        return ""
    highest = getattr(product, "max_price", None)
    amount = format_money(lowest)
    return f"From {amount}" if highest not in (None, lowest) else amount


@register.filter
def arrival(estimate: DeliveryEstimate) -> str:
    """Format a delivery's arrival dates, as "18–24 Dec" or "29 Dec – 4 Jan"."""
    earliest, latest = estimate.earliest, estimate.latest
    if earliest == latest:
        return f"{latest.day} {latest:%b}"
    if (earliest.year, earliest.month) == (latest.year, latest.month):
        return f"{earliest.day}–{latest.day} {latest:%b}"
    return f"{earliest.day} {earliest:%b} – {latest.day} {latest:%b}"


def _shared_start(run: str, word: str) -> int:
    """Return the length of run to mark: word's length, or all of a 3+ letter run."""
    if run.startswith(word):
        return len(word)
    return len(run) if len(run) > 2 and word.startswith(run) else 0
