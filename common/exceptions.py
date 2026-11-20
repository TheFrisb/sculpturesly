from typing import Any, ClassVar

from django.core.exceptions import ValidationError


class BusinessError(ValidationError):
    """Base for a named business-rule failure with a fixed code and message."""

    code: ClassVar[str]
    message: ClassVar[str]

    def __init__(self, **params: Any) -> None:
        super().__init__(self.message, code=self.code, params=params)
