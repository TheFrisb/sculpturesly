from django import template

from catalog.models import AttributeValue, Product, ProductVariant
from catalog.selectors import get_exact_names

register = template.Library()


@register.filter
def centimetres(millimetres: int | None) -> int | None:
    """Convert millimetres to whole centimetres; None stays None."""
    return None if millimetres is None else round(millimetres / 10)


@register.filter
def kilograms(grams: int | None) -> str:
    """Format grams as kilograms without trailing zeros; None gives an empty string."""
    return "" if grams is None else f"{grams / 1000:g}"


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
    """Return the materials and longest side of a variant, formatted like specs.

    Requires the product's material values loaded as materials, as get_cart_summary
    does.
    """
    sides = (variant.height_mm, variant.width_mm, variant.depth_mm)
    longest = max((side for side in sides if side is not None), default=None)
    size_text = "" if longest is None else f"{centimetres(longest)} cm"
    return _joined(variant.product.materials, size_text, separator)


@register.filter
def dimensions(variant: ProductVariant) -> str:
    """Return the variant's known sizes, such as "62 × 22 × 20 cm (H × W × D)"."""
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
def exact_names(values: list[AttributeValue]) -> list[str]:
    """Return the names of attribute values, without Glass beside Cameo glass."""
    return get_exact_names(values=values)


@register.filter
def names(values: list[AttributeValue]) -> str:
    """Join the exact names of attribute values, such as "Bronze and marble"."""
    labels = get_exact_names(values=values)
    return " and ".join(
        [label if index == 0 else label.lower() for index, label in enumerate(labels)]
    )


def _joined(materials: list[AttributeValue], size_text: str, separator: str) -> str:
    """Join the material names and the size, omitting empty parts."""
    return separator.join(part for part in (names(materials), size_text) if part)
