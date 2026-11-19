from common.exceptions import BusinessError


class EmptyCartError(BusinessError):
    """The cart has no lines, or was already turned into an order."""

    code = "empty_cart"
    message = "Your cart is empty."


class EmailRequiredError(BusinessError):
    """Neither the cart nor its user has an email to send the order to."""

    code = "email_required"
    message = "Enter an email address to place the order."


class ShippingAddressRequiredError(BusinessError):
    """A line needs shipping and the cart has no shipping address."""

    code = "shipping_address_required"
    message = "Enter a delivery address to place the order."


class DeliveryUnavailableError(BusinessError):
    """No shipping method can deliver a supplier's items to the address."""

    code = "delivery_unavailable"
    message = "Some pieces in your cart cannot be delivered to this address."


class OrderCanceledError(BusinessError):
    """The order is canceled, so it cannot be paid or shipped; params carry order."""

    code = "order_canceled"
    message = "Order %(order)s is canceled."


class OrderPaidError(BusinessError):
    """The order is no longer unpaid, so it cannot be canceled; params carry order."""

    code = "order_paid"
    message = "Order %(order)s is already paid and cannot be canceled."


class OrderNotPaidError(BusinessError):
    """The order is not paid yet, so nothing of it can ship; params carry order."""

    code = "order_not_paid"
    message = "Order %(order)s is not paid yet."


class FulfillmentNotPendingError(BusinessError):
    """The fulfillment already shipped or was canceled; params carry fulfillment."""

    code = "fulfillment_not_pending"
    message = "Shipment %(fulfillment)s is not waiting to be shipped."


class FulfillmentNotShippedError(BusinessError):
    """The fulfillment is not on its way, so it cannot be delivered."""

    code = "fulfillment_not_shipped"
    message = "Shipment %(fulfillment)s has not been shipped."
