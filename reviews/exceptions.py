from common.exceptions import BusinessError


class ReviewLinkInvalidError(BusinessError):
    """Unknown or expired review invite token."""

    code = "review_link_invalid"
    message = "This link is not valid anymore."


class ReviewNotAllowedError(BusinessError):
    """Line not reviewable, or its order unpaid or with a returned parcel."""

    code = "review_not_allowed"
    message = "This piece can't be reviewed."


class ReviewExistsError(BusinessError):
    """Product already reviewed for this order."""

    code = "review_exists"
    message = "You already reviewed this piece."
