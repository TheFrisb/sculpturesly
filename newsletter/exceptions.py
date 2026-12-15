from common.exceptions import BusinessError


class SubscriptionLinkInvalidError(BusinessError):
    """Unknown subscription token, or an expired unconfirmed sign-up."""

    code = "subscription_link_invalid"
    message = "This link is not valid anymore."


class StockAlertLinkInvalidError(BusinessError):
    """Unknown stock alert token, or an expired unconfirmed alert."""

    code = "stock_alert_link_invalid"
    message = "This link is not valid anymore."
