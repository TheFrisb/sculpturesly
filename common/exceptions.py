from typing import Any, ClassVar

from django.core.exceptions import ValidationError


class BusinessError(ValidationError):
    """Base for a named business-rule failure with a fixed code and message."""

    code: ClassVar[str]
    message: ClassVar[str]

    def __init__(self, **params: Any) -> None:
        super().__init__(self.message, code=self.code, params=params)


class FormerSlugTakenError(BusinessError):
    """A former address leads to its page for good, so no other page can have it."""

    code = "former_slug_taken"
    message = (
        "“%(slug)s” is a former address of “%(page)s” and still leads there. Choose "
        "another one."
    )
