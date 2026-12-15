from decimal import Decimal

from django.utils import timezone

from catalog.models import ProductVariant
from common.money import quantize
from suppliers.models import (
    SupplierFeed,
    SupplierStock,
)

MAX_PRICE_JUMP_PERCENT = 50


def retail_price(*, cost_price: Decimal, feed: SupplierFeed) -> Decimal:
    """Return the shop price a feed gives a cost price.

    Args:
        cost_price: What the supplier charges.
        feed: Feed whose price_multiplier applies.

    Returns:
        cost_price times the multiplier, quantized to 2 places.
    """
    return quantize(cost_price * feed.price_multiplier)


def _follows_feed(*, stock: SupplierStock) -> bool:
    """Tell whether the stock's variant still has the last feed price and no sale."""
    variant = stock.variant
    return variant.compare_at_price is None and variant.price == stock.feed_price


def is_price_held(
    *, stock: SupplierStock, feed_price: Decimal, feed: SupplierFeed
) -> bool:
    """Tell whether a feed price that moved too far is kept off the variant.

    A variant that follows the feed is held when the new feed price is more than
    MAX_PRICE_JUMP_PERCENT away from the last one the same feed gave. The stock
    keeps that last feed price while held, so every import warns again and the
    variant still follows the feed: a feed that comes back re-prices it, and
    editing the price by hand ends the hold.
    """
    old = stock.feed_price
    return (
        _follows_feed(stock=stock)
        and stock.feed_id == feed.pk
        and old is not None
        and old > 0
        and abs(feed_price - old) * 100 > old * MAX_PRICE_JUMP_PERCENT
    )


def reprice_variant(
    *, stock: SupplierStock, feed_price: Decimal
) -> ProductVariant | None:
    """Re-price the stock's variant in memory while it still has the last feed price.

    Returns:
        The variant with price and last_updated_at set, or None when the price was
        edited, already equals feed_price or compare_at_price is set.
    """
    variant = stock.variant
    if not _follows_feed(stock=stock) or variant.price == feed_price:
        return None
    variant.price = feed_price
    variant.last_updated_at = timezone.now()
    return variant
