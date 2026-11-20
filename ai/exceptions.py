from common.exceptions import BusinessError


class ProductHasNoPhotoError(BusinessError):
    """A product without a photo was asked to be described."""

    code = "no_photo"
    message = "%(product)s has no photo to describe."


class UnusableCopyError(BusinessError):
    """A provider wrote copy that cannot be stored as it is."""

    code = "unusable_copy"
    message = "The written %(field)s cannot be used: %(reason)s."
