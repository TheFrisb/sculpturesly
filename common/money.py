from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings

TWO_PLACES = Decimal("0.01")
ZERO = Decimal("0.00")


def quantize(amount: Decimal) -> Decimal:
    """Round amount half-up to two decimal places."""
    return amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def format_money(amount: Decimal) -> str:
    """Return amount as 1,234.50 followed by the store currency."""
    return f"{quantize(amount):,} {settings.STORE_CURRENCY}"


def to_minor_units(amount: Decimal) -> int:
    """Return amount as an integer count of minor units (cents), rounded half-up."""
    return int(quantize(amount) * 100)


def from_minor_units(value: int) -> Decimal:
    """Return the two-place Decimal amount for an integer count of minor units."""
    return quantize(Decimal(value) / 100)
