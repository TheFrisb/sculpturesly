import re
from decimal import Decimal

from django import template
from django.conf import settings
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from catalog.models import Product
from common.money import quantize

register = template.Library()


@register.filter
def money(amount: Decimal | None) -> str:
    """Format amount as 1,234.50 followed by the store currency, empty for None."""
    if amount is None:
        return ""
    return f"{quantize(amount):,} {settings.STORE_CURRENCY}"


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
def centimetres(millimetres: int | None) -> int | None:
    """Convert millimetres to whole centimetres, None staying None."""
    return None if millimetres is None else round(millimetres / 10)


@register.filter
def kilograms(grams: int | None) -> str:
    """Format grams as kilograms without trailing zeros, empty for None."""
    return "" if grams is None else f"{grams / 1000:g}"


@register.filter
def specs(product: Product, separator: str = " · ") -> str:
    """Describe a list_products row by materials and size, such as "Bronze · 93 cm"."""
    parts = [" and ".join(material.name for material in product.materials)]
    if product.size_mm is not None:
        parts.append(f"{centimetres(product.size_mm)} cm")
    return separator.join(part for part in parts if part)
