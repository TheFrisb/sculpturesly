from common.exceptions import BusinessError


class UnusableTagError(BusinessError):
    """A tag name without a letter or digit, or a kind that does not exist."""

    code = "unusable_tag"
    message = '"%(name)s" cannot be used as a tag.'


class TagHasNoAttributeError(BusinessError):
    """Using a tag as a filter value when no attribute is named like its kind."""

    code = "tag_has_no_attribute"
    message = "No attribute has the slug %(kind)s, so %(tag)s has no filter to join."
