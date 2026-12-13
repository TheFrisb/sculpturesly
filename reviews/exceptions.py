from common.exceptions import BusinessError


class ReviewLinkInvalidError(BusinessError):
    """No invite has the link's token, or the invite is too old to use."""

    code = "review_link_invalid"
    message = "This link is not valid anymore."


class ReviewNotAllowedError(BusinessError):
    """The line is not in the invite's order, or the order is no longer paid."""

    code = "review_not_allowed"
    message = "This piece can't be reviewed."


class ReviewExistsError(BusinessError):
    """The order line already has a review."""

    code = "review_exists"
    message = "You already reviewed this piece."
