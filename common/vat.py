import re

from django.core.exceptions import ValidationError

VAT_NUMBER_LENGTH = 20
SEPARATORS = re.compile(r"[\s.\-/]+")
VAT_NUMBER = re.compile(r"[A-Z]{2}[A-Z0-9+*]{2,13}")


def clean_vat_number(value: str) -> str:
    """Return a VAT number in capitals without spaces, dots or dashes.

    Only its shape is checked: a country prefix and 2 to 13 characters, with a digit
    among them. Whether the number is registered is not looked up.

    Raises:
        ValidationError: when the value does not look like a VAT number.
    """
    number = SEPARATORS.sub("", value).upper()
    if number and not (
        VAT_NUMBER.fullmatch(number) and any(sign.isdigit() for sign in number)
    ):
        raise ValidationError(
            "Start with the country code, such as DE123456789", code="invalid"
        )
    return number
