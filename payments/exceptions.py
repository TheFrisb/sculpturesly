from common.exceptions import BusinessError


class PaymentUnavailableError(BusinessError):
    """The payment provider refused a request or could not be reached."""

    code = "payment_unavailable"
    message = "We couldn't reach the payment page. Nothing has been charged."


class UnmatchedChargeError(BusinessError):
    """A refund or dispute references an unknown payment; params carry reference."""

    code = "unmatched_charge"
    message = "No payment has the provider reference %(reference)s."
