from common.exceptions import BusinessError


class ProductHasNoPhotoError(BusinessError):
    """A text provider cannot be asked about a product without a photo."""

    code = "no_photo"
    message = "%(product)s has no photo to describe."


class UnusableCopyError(BusinessError):
    """A provider wrote copy that cannot be stored as it is."""

    code = "unusable_copy"
    message = "The written %(field)s cannot be used: %(reason)s."
