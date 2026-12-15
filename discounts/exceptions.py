from common.exceptions import BusinessError


class VoucherNotFoundError(BusinessError):
    """No active voucher has the code, or it has not started yet."""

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


class VoucherNotYoursError(BusinessError):
    """The voucher is restricted to an email address other than the order's."""

    code = "voucher_not_yours"
    message = "That code belongs to another email address."


class VoucherMinimumError(BusinessError):
    """The subtotal is below the voucher's minimum; params carry minimum."""

    code = "voucher_minimum"
    message = "That code needs a subtotal of at least %(minimum)s."
