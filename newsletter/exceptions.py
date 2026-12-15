from common.exceptions import BusinessError


class SubscriptionLinkInvalidError(BusinessError):
    """No sign-up has the link's token, or an unconfirmed one's link expired."""

    code = "subscription_link_invalid"
    message = "This link is not valid anymore."


class StockAlertLinkInvalidError(BusinessError):
    """No alert has the link's token, or an unconfirmed one's link expired."""

    code = "stock_alert_link_invalid"
    message = "This link is not valid anymore."
