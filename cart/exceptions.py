from common.exceptions import BusinessError


class InvalidQuantityError(BusinessError):
    """A cart quantity is below the allowed minimum."""

    code = "invalid_quantity"
    message = "Quantity must be at least %(minimum)s."


class ProductUnavailableError(BusinessError):
    """The variant's product is not published, so it cannot be in a cart."""

    code = "product_unavailable"
    message = "%(variant)s is no longer available."


class QuantityUnavailableError(BusinessError):
    """A cart line asks for more units than suppliers have; params carry available."""

    code = "quantity_unavailable"
    message = "Only %(available)s of %(variant)s available."


class CartGoneError(BusinessError):
    """A cart was asked for after it was ordered or deleted."""

    code = "cart_gone"
    message = "This cart was already ordered."
