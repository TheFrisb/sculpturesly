import re
from decimal import Decimal

from django import template
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from catalog.models import AttributeValue, Product, ProductVariant
from common.money import format_money
from common.search import search_words
from shipping.selectors import DeliveryEstimate

register = template.Library()
WORD_RUNS = re.compile(r"([^\W_]+)")


@register.filter
def money(amount: Decimal | None) -> str:
    """Format amount as 1,234.50 followed by the store currency, empty for None."""
    if amount is None:
        return ""
    return format_money(amount)


@register.filter
def without_article(name: str) -> str:
    """Drop a leading "A " or "An " from name and capitalise what is left."""
    for article in ("a ", "an "):
        if name.lower().startswith(article):
            name = name[len(article) :]
            break
    return name[:1].upper() + name[1:]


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
def centimetres(millimetres: int | None) -> int | None:
    """Convert millimetres to whole centimetres, None staying None."""
    return None if millimetres is None else round(millimetres / 10)


@register.filter
def kilograms(grams: int | None) -> str:
    """Format grams as kilograms without trailing zeros, empty for None."""
    return "" if grams is None else f"{grams / 1000:g}"


@register.filter
def specs(product: Product, separator: str = " · ") -> str:
    """Describe a list_products row by materials and size, such as "Bronze · 93 cm".

    A product whose sizes differ shows the range, such as "Bronze · 30–93 cm".
    """
    smallest = getattr(product, "min_size_mm", None)
    size = (
        f"{centimetres(smallest)}–{centimetres(product.size_mm)} cm"
        if smallest is not None
        and product.size_mm is not None
        and centimetres(smallest) != centimetres(product.size_mm)
        else product.size_mm
    )
    return _specs(product.materials, size, separator)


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


@register.filter
def variant_specs(variant: ProductVariant, separator: str = " · ") -> str:
    """Describe a variant like specs, from its longest side.

    The product's material values must be loaded as materials, as get_cart_summary
    does.
    """
    sides = (variant.height_mm, variant.width_mm, variant.depth_mm)
    size = max((side for side in sides if side is not None), default=None)
    return _specs(variant.product.materials, size, separator)


@register.filter
def dimensions(variant: ProductVariant) -> str:
    """List the variant's known sizes, such as "62 × 22 × 20 cm (H × W × D)"."""
    sides = [
        (centimetres(side), letter)
        for side, letter in (
            (variant.height_mm, "H"),
            (variant.width_mm, "W"),
            (variant.depth_mm, "D"),
        )
        if side is not None
    ]
    if not sides:
        return ""
    sizes = " × ".join(str(size) for size, _ in sides)
    return f"{sizes} cm ({' × '.join(letter for _, letter in sides)})"


@register.filter
def names(values: list[AttributeValue]) -> str:
    """Join the names of attribute values, such as "Bronze and marble"."""
    labels = [value.name for value in values]
    return " and ".join(
        [label if index == 0 else label.lower() for index, label in enumerate(labels)]
    )


def _specs(
    materials: list[AttributeValue], size_mm: int | str | None, separator: str
) -> str:
    """Join the material names and the size, leaving out what lacks.

    size_mm in millimetres is written in centimetres; a ready range is kept.
    """
    parts = [" and ".join(material.name for material in materials)]
    if isinstance(size_mm, str):
        parts.append(size_mm)
    elif size_mm is not None:
        parts.append(f"{centimetres(size_mm)} cm")
    return separator.join(part for part in parts if part)


def _shared_start(run: str, word: str) -> int:
    """Return how much of run to mark: word's length, or all of a 3+ letter run."""
    if run.startswith(word):
        return len(word)
    return len(run) if len(run) > 2 and word.startswith(run) else 0
