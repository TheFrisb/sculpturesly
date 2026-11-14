from decimal import Decimal

from django import template
from django.conf import settings

from common.money import quantize

register = template.Library()


@register.filter
def money(amount: Decimal | None) -> str:
    """Format amount with two decimals and the store currency, empty for None."""
    if amount is None:
        return ""
    return f"{quantize(amount)} {settings.STORE_CURRENCY}"
