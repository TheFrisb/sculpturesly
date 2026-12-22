from common.exceptions import BusinessError


class InsufficientStockError(BusinessError):
    """A stock change would make a quantity negative or over-allocate the row."""

    code = "insufficient_stock"
    message = "Insufficient stock for %(stock)s."


class TooManyDeactivationsError(BusinessError):
    """A feed import would deactivate too large a share of the feed's items."""

    code = "too_many_deactivations"
    message = (
        "Import would deactivate %(count)s of %(total)s active items; "
        "use force if the feed really shrank."
    )


class ItemHasNoFeedError(BusinessError):
    code = "item_without_feed"
    message = "%(item)s has no feed to make a product from."


class ItemHasProductError(BusinessError):
    """An item that has a product was asked to go back to undecided."""

    code = "item_has_product"
    message = "%(item)s has a product, so it can only be accepted or rejected."


class ItemProductInUseError(BusinessError):
    """An item was rejected while its product is more than the import made."""

    code = "item_product_in_use"
    message = (
        "%(item)s has a product that was published, written or extended; "
        "delete it under Products first."
    )


class ItemConflictError(BusinessError):
    code = "item_conflict"
    message = (
        "%(item)s cannot get a product: its SKU already belongs to another "
        "variant or stock row."
    )


class UnknownFeedParserError(BusinessError):
    """A feed names a parser that settings do not configure."""

    code = "unknown_parser"
    message = "Unknown feed parser %(key)s."


class UnreadableFeedError(BusinessError):
    """A feed file is not XML, or breaks off before its end."""

    code = "unreadable_feed"
    message = "The feed file is not valid XML: %(reason)s."


class UnknownStockStatusError(BusinessError):
    """A feed row has a stock word the parser cannot map to a quantity."""

    code = "unknown_stock_status"
    message = "Unknown stock status %(stock)r."
