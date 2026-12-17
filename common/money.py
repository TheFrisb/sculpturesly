from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings

TWO_PLACES = Decimal("0.01")
ZERO = Decimal("0.00")
OTHER_DECIMAL_CURRENCIES = frozenset(
    {
        "BHD",
        "BIF",
        "CLP",
        "DJF",
        "GNF",
        "HUF",
        "ISK",
        "JOD",
        "JPY",
        "KMF",
        "KRW",
        "KWD",
        "MGA",
        "OMR",
        "PYG",
        "RWF",
        "TND",
        "TWD",
        "UGX",
        "VND",
        "VUV",
        "XAF",
        "XOF",
        "XPF",
    }
)


def two_decimal_currency(code: str) -> str:
    """Return a currency code, refusing one that does not count in hundredths.

    Amounts are stored with two decimals and sent to the payment provider as cents,
    which would charge a currency without decimals, such as JPY, a hundred times
    too much.

    Raises:
        ValueError: when the currency has no minor unit, three decimals, or must be
            charged in whole units.
    """
    if code.upper() in OTHER_DECIMAL_CURRENCIES:
        raise ValueError(
            f"STORE_CURRENCY {code} is not supported: the store counts every amount "
            "in hundredths."
        )
    return code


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
