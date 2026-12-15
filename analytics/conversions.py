import json
from dataclasses import asdict, dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from typing import Any, Self

import phonenumbers
from django.conf import settings

from common.emails import normalize_email

META = "meta"
TIKTOK = "tiktok"
PINTEREST = "pinterest"
PLATFORM_NAMES = {
    META: "Meta (Facebook, Instagram)",
    TIKTOK: "TikTok",
    PINTEREST: "Pinterest",
}


class Conversion(StrEnum):
    """Events reported to the ad platforms, under Meta's names."""

    VIEW_CONTENT = "ViewContent"
    SEARCH = "Search"
    ADD_TO_CART = "AddToCart"
    INITIATE_CHECKOUT = "InitiateCheckout"
    COMPLETE_REGISTRATION = "CompleteRegistration"
    LEAD = "Lead"
    CONTACT = "Contact"
    PURCHASE = "Purchase"


TIKTOK_NAMES = {Conversion.LEAD: "SubmitForm"}
PINTEREST_NAMES = {
    Conversion.VIEW_CONTENT: "page_visit",
    Conversion.SEARCH: "search",
    Conversion.ADD_TO_CART: "add_to_cart",
    Conversion.INITIATE_CHECKOUT: "initiate_checkout",
    Conversion.COMPLETE_REGISTRATION: "signup",
    Conversion.LEAD: "lead",
    Conversion.CONTACT: "contact",
    Conversion.PURCHASE: "checkout",
}


@dataclass(frozen=True, slots=True)
class Item:
    """One product in an event, identified by SKU as in the catalog feeds."""

    sku: str
    name: str
    quantity: int
    price: Decimal


@dataclass(frozen=True, slots=True)
class Person:
    """Visitor data the ad platforms match to an account.

    The IP address, user agent and cookie values are stored raw; every personal detail
    is a SHA-256 hash from hash_details. phone hashes the international digits alone
    (Meta, Pinterest) and phone_plus the same digits after a plus sign (TikTok). epik
    is Pinterest's click id.
    """

    ip: str = ""
    user_agent: str = ""
    fbp: str = ""
    fbc: str = ""
    ttp: str = ""
    ttclid: str = ""
    epik: str = ""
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
    """Platform-independent event for the ad platforms.

    id is shared with the browser's copy so that a platform counts the event once.
    time is in Unix seconds.
    """

    name: str
    id: str
    time: int
    url: str
    person: Person
    items: tuple[Item, ...] = ()
    value: Decimal | None = None
    currency: str = ""
    order_id: str = ""

    def to_payload(self) -> dict[str, Any]:
        """Return the event as JSON-serializable data for a task argument."""
        return json.loads(json.dumps(asdict(self), default=str))

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Self:
        """Rebuild an event from the output of to_payload."""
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
            order_id=payload["order_id"],
        )


def platforms() -> tuple[str, ...]:
    """Return the ad platforms whose pixel or tag is enabled."""
    enabled = {
        META: settings.META_PIXEL_ENABLED,
        TIKTOK: settings.TIKTOK_PIXEL_ENABLED,
        PINTEREST: settings.PINTEREST_TAG_ENABLED,
    }
    return tuple(platform for platform, is_on in enabled.items() if is_on)


def platform_names() -> str:
    """Return the enabled ad platforms as text, such as "TikTok and Pinterest"."""
    names = [PLATFORM_NAMES[platform] for platform in platforms()]
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def hash_value(value: str) -> str:
    """Return the SHA-256 hex digest of value, or "" when it is empty."""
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
    """Normalize and hash a customer's details as the ad platforms require.

    Values are lowercased, names and cities reduced to letters, and postcodes to
    letters and digits. Phone numbers are converted to international form.

    Args:
        phone: Phone number as typed. Without a country code it is read as a number of
            country; an invalid number is left out.
        country: Two-letter country code.
        external_id: The shop's own customer id.

    Returns:
        The hashed fields of a Person; an empty detail stays empty.
    """
    digits = _international_digits(phone=phone, country=country)
    return {
        "email": hash_value(normalize_email(email)),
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
    """Return only the letters of text, in lowercase."""
    return "".join(char for char in text.lower() if char.isalpha())


def _international_digits(*, phone: str, country: str) -> str:
    """Return phone in E.164 form without the plus sign, or "" when invalid."""
    phone = phone.strip()
    if phone.startswith("00"):
        phone = f"+{phone[2:]}"
    try:
        number = phonenumbers.parse(phone, country.strip().upper() or None)
    except phonenumbers.NumberParseException:
        return ""
    if not phonenumbers.is_valid_number(number):
        return ""
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)[1:]
