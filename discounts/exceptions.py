from common.exceptions import BusinessError


class VoucherNotFoundError(BusinessError):
    """No active voucher has the code, or its start has not come yet."""

    code = "voucher_not_found"
    message = "That code isn't valid."


class VoucherExpiredError(BusinessError):
    """The voucher's end has passed."""

    code = "voucher_expired"
    message = "That code has expired."


class VoucherUsedUpError(BusinessError):
    """The voucher reached its usage limit, overall or for this customer."""

    code = "voucher_used_up"
    message = "That code has already been used."


class VoucherMinimumError(BusinessError):
    """The pieces cost less than the voucher's minimum; params carry minimum."""

    code = "voucher_minimum"
    message = "That code needs a subtotal of at least %(minimum)s."
