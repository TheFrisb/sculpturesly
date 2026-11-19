from decimal import Decimal

from django import template
from django.conf import settings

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
