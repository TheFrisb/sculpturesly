from common.exceptions import BusinessError


class SubscriptionLinkInvalidError(BusinessError):
    """No sign-up has the link's token, or an unconfirmed one's link expired."""

    code = "subscription_link_invalid"
    message = "This link is not valid anymore."
