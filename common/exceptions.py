from typing import Any, ClassVar

from django.core.exceptions import ValidationError


class BusinessError(ValidationError):
    """Base for a named business-rule failure with a fixed code and message.

    Use by subclassing in an app's exceptions.py and raising with the message
    params as keywords; it stays a ValidationError, so forms, the admin and
    except ValidationError handle it unchanged.
    """

    code: ClassVar[str]
    message: ClassVar[str]

    def __init__(self, **params: Any) -> None:
        super().__init__(self.message, code=self.code, params=params)
