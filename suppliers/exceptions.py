from common.exceptions import BusinessError


class InsufficientStockError(BusinessError):
    """A stock change would make a quantity negative or over-allocate the row."""

    code = "insufficient_stock"
    message = "Insufficient stock for %(stock)s."


class TooManyDeactivationsError(BusinessError):
    """A feed import would deactivate too large a share of the active stocks."""

    code = "too_many_deactivations"
    message = (
        "Import would deactivate %(count)s of %(total)s active stocks; "
        "use force if the feed really shrank."
    )


class UnknownFeedParserError(BusinessError):
    """A feed names a parser that settings do not configure."""

    code = "unknown_parser"
    message = "Unknown feed parser %(key)s."


class UnknownStockStatusError(BusinessError):
    """A feed row has a stock word the parser cannot map to a quantity."""

    code = "unknown_stock_status"
    message = "Unknown stock status %(stock)r."
