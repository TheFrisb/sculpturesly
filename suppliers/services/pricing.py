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
    """Return cost_price times the feed's price_multiplier, quantized to 2 places."""
    return quantize(cost_price * feed.price_multiplier)


def _follows_feed(*, stock: SupplierStock) -> bool:
    """Return whether the variant is at the last feed price and not on sale."""
    variant = stock.variant
    return variant.compare_at_price is None and variant.price == stock.feed_price


def is_price_held(
    *, stock: SupplierStock, feed_price: Decimal, feed: SupplierFeed
) -> bool:
    """Return whether a feed price jump is too large to apply to the variant.

    Applies to a variant at the last feed price when the same feed's new price differs
    by more than MAX_PRICE_JUMP_PERCENT. The caller must keep stock.feed_price
    unchanged while held, so that the variant still follows the feed and later imports
    compare against the same price.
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
    """Set the feed price on the stock's variant in memory if it follows the feed.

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
