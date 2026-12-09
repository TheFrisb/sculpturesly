import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from typing import Any, Self

from django.conf import settings

META = "meta"
TIKTOK = "tiktok"


class Conversion(StrEnum):
    """Every event the shop reports to the ad platforms, under Meta's name for it."""

    VIEW_CONTENT = "ViewContent"
    SEARCH = "Search"
    ADD_TO_CART = "AddToCart"
    INITIATE_CHECKOUT = "InitiateCheckout"
    COMPLETE_REGISTRATION = "CompleteRegistration"
    LEAD = "Lead"
    CONTACT = "Contact"
    PURCHASE = "Purchase"


TIKTOK_NAMES = {Conversion.LEAD: "SubmitForm"}


@dataclass(frozen=True, slots=True)
class Item:
    """One piece an event is about, known to the catalog feeds by its SKU."""

    sku: str
    name: str
    quantity: int
    price: Decimal


@dataclass(frozen=True, slots=True)
class Person:
    """Who an event is about, as the ad platforms match them to an account.

    The browser's address, name and pixel cookies are kept as they came. Every
    personal detail is a SHA-256 hash from hash_details, never the detail itself.
    phone hashes the digits alone, as Meta matches them, and phone_plus the same
    digits after a plus sign, as TikTok does.
    """

    ip: str = ""
    user_agent: str = ""
    fbp: str = ""
    fbc: str = ""
    ttp: str = ""
    ttclid: str = ""
    email: str = ""
    phone: str = ""
    phone_plus: str = ""
    first_name: str = ""
    last_name: str = ""
    city: str = ""
    postal_code: str = ""
    country: str = ""
    external_id: str = ""


@dataclass(frozen=True, slots=True)
class ConversionEvent:
    """One event for the ad platforms, the same whichever platform receives it.

    id is shared with the copy the visitor's browser reports, so a platform that
    gets both counts the event once. time is in seconds since 1970.
    """

    name: str
    id: str
    time: int
    url: str
    person: Person
    items: tuple[Item, ...] = ()
    value: Decimal | None = None
    currency: str = ""
    search: str = ""
    order_id: str = ""

    def to_payload(self) -> dict[str, Any]:
        """Return the event as JSON-serializable data, for a task to carry."""
        return json.loads(json.dumps(asdict(self), default=str))

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Self:
        """Return the event to_payload described."""
        value = payload["value"]
        return cls(
            name=payload["name"],
            id=payload["id"],
            time=payload["time"],
            url=payload["url"],
            person=Person(**payload["person"]),
            items=tuple(
                Item(
                    sku=item["sku"],
                    name=item["name"],
                    quantity=item["quantity"],
                    price=Decimal(item["price"]),
                )
                for item in payload["items"]
            ),
            value=None if value is None else Decimal(value),
            currency=payload["currency"],
            search=payload["search"],
            order_id=payload["order_id"],
        )


def platforms() -> tuple[str, ...]:
    """Return the ad platforms whose pixel is switched on."""
    enabled = {
        META: settings.META_PIXEL_ENABLED,
        TIKTOK: settings.TIKTOK_PIXEL_ENABLED,
    }
    return tuple(platform for platform, is_on in enabled.items() if is_on)


def hash_value(value: str) -> str:
    """Return the SHA-256 of value as hex digits; an empty value stays empty."""
    return sha256(value.encode()).hexdigest() if value else ""


def hash_details(
    *,
    email: str = "",
    phone: str = "",
    first_name: str = "",
    last_name: str = "",
    city: str = "",
    postal_code: str = "",
    country: str = "",
    external_id: str = "",
) -> dict[str, str]:
    """Hash a customer's details the way the ad platforms hash their own.

    Each detail is first written the way the platforms expect it: lowercase,
    names and cities as letters only, the postcode without spaces or dashes. A
    phone number is used only when it starts with + or 00, because one without a
    country code cannot be matched.

    Args:
        email: Email address.
        phone: Phone number as the customer typed it.
        first_name: First name.
        last_name: Last name.
        city: City.
        postal_code: Postcode.
        country: Two-letter country code.
        external_id: The shop's own id of the customer.

    Returns:
        The personal fields of a Person; a detail that was empty stays empty.
    """
    digits = _international_digits(phone)
    return {
        "email": hash_value(email.strip().lower()),
        "phone": hash_value(digits),
        "phone_plus": hash_value(f"+{digits}" if digits else ""),
        "first_name": hash_value(_letters(first_name)),
        "last_name": hash_value(_letters(last_name)),
        "city": hash_value(_letters(city)),
        "postal_code": hash_value(
            "".join(char for char in postal_code.lower() if char.isalnum())
        ),
        "country": hash_value(country.strip().lower()),
        "external_id": hash_value(external_id),
    }


def _letters(text: str) -> str:
    """Return the letters of text in lowercase, without spaces or punctuation."""
    return "".join(char for char in text.lower() if char.isalpha())


def _international_digits(phone: str) -> str:
    """Return the digits of a phone number written with its country code, else ""."""
    phone = phone.strip()
    digits = "".join(char for char in phone if char.isdigit())
    if phone.startswith("+"):
        return digits
    if phone.startswith("00"):
        return digits[2:]
    return ""
