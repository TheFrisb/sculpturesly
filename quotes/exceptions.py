from common.exceptions import BusinessError


class NothingToQuoteError(BusinessError):
    """The cart holds no piece to ask a delivery price for."""

    code = "nothing_to_quote"
    message = "There is no piece to ask a delivery price for. Your cart is empty."


class QuoteClosedError(BusinessError):
    """The quote is not in a state in which the step can be taken."""

    code = "quote_closed"
    message = "This has changed since you opened the page. Look at it again."


class QuoteExpiredError(BusinessError):
    """The last day of the quote has passed."""

    code = "quote_expired"
    message = "The last day of this quote has passed. Ask for a new price."


class QuoteBeingPaidError(BusinessError):
    """An order of the quote waits for its payment, or is paid."""

    code = "quote_being_paid"
    message = "This quote is being paid, or was paid already."


class PriceIncompleteError(BusinessError):
    """A price cannot be sent without its cost and its days."""

    code = "price_incomplete"
    message = (
        "Enter the delivery price, its cost and the working days, or the weight of "
        "every piece that has none so the parcel price can be used."
    )


class DaysTooFewError(BusinessError):
    """The days from payment to delivery are out of order or too few."""

    code = "days_too_few"
    message = (
        "The working days from payment to delivery run from the fewest to the most, "
        "and the most is at least 2."
    )


class ReturnCostRequiredError(BusinessError):
    """EU law wants the cost of the return stated for a piece no post office takes."""

    code = "return_cost_required"
    message = "Enter what a return costs: a piece here is too heavy for a parcel."


class NoPieceLeftError(BusinessError):
    """Every piece of the quote was marked as undeliverable."""

    code = "no_piece_left"
    message = "Every piece is left out. Answer that it cannot be delivered instead."
