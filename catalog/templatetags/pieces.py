from django import template

from catalog.models import AttributeValue, Product, ProductVariant
from catalog.selectors import get_exact_names
from common.money import format_money

register = template.Library()


@register.filter
def centimetres(millimetres: int | None) -> int | None:
    """Convert millimetres to whole centimetres; None stays None."""
    return None if millimetres is None else round(millimetres / 10)


@register.filter
def exact_centimetres(millimetres: int) -> str:
    """Return millimetres as centimetres, with a decimal only when there is one."""
    return f"{millimetres / 10:g}"


@register.filter
def compared(variant: ProductVariant, other: ProductVariant) -> str:
    """Return how much taller a variant is than another, such as "16 cm shorter".

    Empty when the height of either is unknown.
    """
    if not variant.height_mm or not other.height_mm:
        return ""
    difference = round(variant.height_mm / 10) - round(other.height_mm / 10)
    if not difference:
        return "The same height"
    return f"{abs(difference)} cm {'taller' if difference > 0 else 'shorter'}"


@register.filter
def kilograms(grams: int | None) -> str:
    """Format grams as kilograms without trailing zeros; None gives an empty string."""
    return "" if grams is None else f"{grams / 1000:g}"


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
def specs(product: Product, separator: str = " · ") -> str:
    """Return the materials and size of a list_products row, such as "Bronze · 93 cm".

    Variants of different sizes give a range, such as "Bronze · 30–93 cm".
    """
    return _joined(product.materials, size(product), separator)


@register.filter
def size(product: Product) -> str:
    """Return the size of a list_products row, such as "93 cm"; empty when unknown.

    Variants of different sizes give a range, such as "30–93 cm".
    """
    if product.size_mm is None:
        return ""
    largest = centimetres(product.size_mm)
    smallest = centimetres(getattr(product, "min_size_mm", None))
    if smallest is None or smallest == largest:
        return f"{largest} cm"
    return f"{smallest}–{largest} cm"


@register.filter
def variant_specs(variant: ProductVariant, separator: str = " · ") -> str:
    """Return the materials and sizes of a variant, "Bronze · 62 × 22 × 20 cm".

    Requires the product's material values loaded as materials, as get_cart_summary
    does.
    """
    return _joined(variant.product.materials, sizes(variant), separator)


@register.filter
def sizes(variant: ProductVariant) -> str:
    """Return the variant's known sizes, such as "62 × 22.5 × 20 cm"; empty if none."""
    sides = [exact_centimetres(side) for side, _ in _sides(variant)]
    return f"{' × '.join(sides)} cm" if sides else ""


@register.filter
def longest_first(variant: ProductVariant) -> str:
    """Return the variant's known sizes from the longest to the shortest."""
    sides = sorted((side for side, _ in _sides(variant)), reverse=True)
    return (
        f"{' × '.join(exact_centimetres(side) for side in sides)} cm" if sides else ""
    )


@register.filter
def size_letters(variant: ProductVariant) -> str:
    """Return what the numbers of sizes stand for, such as "H × W × D"."""
    return " × ".join(letter for _, letter in _sides(variant))


@register.filter
def names(values: list[AttributeValue]) -> str:
    """Join the exact names of attribute values, such as "Bronze and marble"."""
    labels = get_exact_names(values=values)
    return " and ".join(
        [label if index == 0 else label.lower() for index, label in enumerate(labels)]
    )


def _sides(variant: ProductVariant) -> list[tuple[int, str]]:
    """Return the variant's known sides in millimetres, each with its letter."""
    return [
        (side, letter)
        for side, letter in (
            (variant.height_mm, "H"),
            (variant.width_mm, "W"),
            (variant.depth_mm, "D"),
        )
        if side is not None
    ]


def _joined(materials: list[AttributeValue], size_text: str, separator: str) -> str:
    """Join the material names and the size, omitting empty parts."""
    return separator.join(part for part in (names(materials), size_text) if part)
