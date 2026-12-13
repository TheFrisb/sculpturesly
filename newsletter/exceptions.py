from common.exceptions import BusinessError


class SubscriptionLinkInvalidError(BusinessError):
    """No sign-up has the link's token, or an unconfirmed one's link expired."""

    code = "subscription_link_invalid"
    message = "This link is not valid anymore."


class StockAlertLinkInvalidError(BusinessError):
    """No alert has the link's token, or an unconfirmed one's link expired."""

    code = "stock_alert_link_invalid"
    message = "This link is not valid anymore."


class StockAlertLimitError(BusinessError):
    """The address was sent as many alert links in the last hour as it may get."""

    code = "stock_alert_limit"
    message = (
        "We've emailed this address several links in the last hour. Open one of "
        "those, or try again later."
    )
