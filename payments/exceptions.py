from common.exceptions import BusinessError


class PaymentUnavailableError(BusinessError):
    """The payment provider refused a request or could not be reached."""

    code = "payment_unavailable"
    message = "We couldn't reach the payment page. Nothing has been charged."


class PaymentDeclinedError(BusinessError):
    """The customer's payment method was refused; params carry the provider's detail."""

    code = "payment_declined"
    message = "%(detail)s Nothing has been charged."


class PaymentRefusalsExceededError(BusinessError):
    """The email's payments were refused too many times in a short while."""

    code = "payment_refusals_exceeded"
    message = (
        "Too many payments were declined for this email address. Nothing has been "
        "charged. Try again in an hour, or write to us and we will help."
    )


class PaymentAmountChangedError(BusinessError):
    """The order's total differs from the amount the customer agreed to pay."""

    code = "payment_amount_changed"
    message = (
        "Your total changed while you were paying. Nothing has been charged. "
        "Check the new total and pay again."
    )


class UnmatchedChargeError(BusinessError):
    """A refund or dispute references an unknown payment; params carry reference."""

    code = "unmatched_charge"
    message = "No payment has the provider reference %(reference)s."
