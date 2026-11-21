from common.exceptions import BusinessError


class UnknownItemError(BusinessError):
    """A bundle names a supplier item this side does not have."""

    code = "unknown_item"
    message = "No item %(sku)s of supplier %(supplier)s here; import the feed first."


class InvalidBundleError(BusinessError):
    """A bundle is not shaped the way get_item_bundle makes it."""

    code = "invalid_bundle"
    message = "The bundle cannot be read: %(reason)s."


class MissingPhotosError(BusinessError):
    """A bundle names photo files that are not in storage yet; names lists them."""

    code = "missing_photos"
    message = "These photo files have to be sent first: %(names)s."

    def __init__(self, *, names: list[str]) -> None:
        super().__init__(names=", ".join(names))
        self.names = names


class InvalidPhotoError(BusinessError):
    """A pushed photo file cannot be kept."""

    code = "invalid_photo"
    message = "The photo cannot be stored: %(reason)s."


class FeedImportRunningError(BusinessError):
    """A feed file arrived while an import of that feed is still running."""

    code = "import_running"
    message = "An import of %(feed)s is still running; send the file again later."
