import json
import time
from collections.abc import Iterable
from decimal import Decimal
from ipaddress import ip_address
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit
from uuid import uuid4

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.urls import Resolver404, resolve, reverse

from analytics.conversions import (
    META,
    PINTEREST,
    PINTEREST_NAMES,
    TIKTOK,
    TIKTOK_NAMES,
    Conversion,
    ConversionEvent,
    Item,
    Person,
    hash_details,
    hash_value,
    platforms,
)
from analytics.tasks import send_conversion_task
from catalog.models import ProductVariant
from common.htmx import add_trigger
from common.money import ZERO
from common.seo import absolute_url
from common.tasks import enqueue_on_commit

CONSENT_COOKIE = "consent"
ADS_PURPOSE = "ads"
TRACK_TRIGGER = "ads:track"
USER_AGENT_LENGTH = 500
SEARCH_PARAMETER = "q"


def ads_purpose() -> str:
    """Return the consent purpose for ads, such as "ads-meta-pinterest".

    It names the enabled platforms, so enabling another one invalidates earlier consent.
    """
    return "-".join([ADS_PURPOSE, *sorted(platforms())])


def has_ads_consent(request: HttpRequest) -> bool:
    """Return whether the visitor allowed ads for the enabled platforms."""
    return has_consent(request, ads_purpose())


def has_consent(request: HttpRequest, purpose: str) -> bool:
    """Return whether the consent cookie allows purpose, such as "statistics"."""
    return purpose in request.COOKIES.get(CONSENT_COOKIE, "").split(".")


def get_pixel_settings(request: HttpRequest) -> dict[str, Any] | None:
    """Return the browser's ad pixel settings for a public page.

    Returns:
        The id of each enabled pixel under meta, tiktok and pinterest, the consent
        purpose under purpose and, for a signed-in customer, the hashed email and id
        under match. None for staff, for a request without a user, and while every
        pixel is off.
    """
    enabled = platforms()
    user = getattr(request, "user", None)
    if not enabled or user is None or user.is_staff:
        return None
    pixels: dict[str, Any] = {}
    if META in enabled:
        pixels[META] = settings.META_PIXEL_ID
    if TIKTOK in enabled:
        pixels[TIKTOK] = settings.TIKTOK_PIXEL_ID
    if PINTEREST in enabled:
        pixels[PINTEREST] = settings.PINTEREST_TAG_ID
    pixels["purpose"] = ads_purpose()
    if user.is_authenticated:
        pixels["match"] = {
            "email": hash_details(email=user.email)["email"],
            "external_id": hash_value(str(user.pk)),
        }
    return pixels


def read_visitor(request: HttpRequest, *, email: str = "") -> Person | None:
    """Return the visitor's data for ad platform matching.

    Args:
        request: The current request.
        email: Address the visitor just entered; defaults to a signed-in customer's own.

    Returns:
        The raw IP address, user agent and cookie values, with the email, name and
        customer id hashed. None for staff, for a request without a user, while every
        pixel is off, and without ads consent.
    """
    user = getattr(request, "user", None)
    if not platforms() or user is None or user.is_staff:
        return None
    if not has_ads_consent(request):
        return None
    details = hash_details(email=email)
    if user.is_authenticated:
        details = hash_details(
            email=email or user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            external_id=str(user.pk),
        )
    return Person(
        ip=_client_ip(request),
        user_agent=request.headers.get("User-Agent", "")[:USER_AGENT_LENGTH],
        fbp=request.COOKIES.get("_fbp", ""),
        fbc=_click_id(request),
        ttp=request.COOKIES.get("_ttp", ""),
        ttclid=request.COOKIES.get("ttclid", ""),
        epik=request.COOKIES.get("_epik", "") or request.GET.get("epik", ""),
        **details,
    )


def piece(variant: ProductVariant, *, quantity: int = 1) -> Item:
    """Return a variant as an event Item; requires its product to be loaded."""
    return Item(
        sku=variant.sku,
        name=variant.product.name,
        quantity=quantity,
        price=variant.price,
    )


def page_conversion(
    request: HttpRequest,
    conversion: Conversion,
    *,
    items: Iterable[Item] = (),
    value: Decimal | None = None,
    email: str = "",
    event_id: str = "",
) -> dict[str, Any] | None:
    """Report an event that occurs on a full page load, such as a product view.

    With ads consent, queues the server's copy for each enabled platform on commit,
    except for a prefetch. The browser's copy has the same id, so each platform counts
    the event once.

    Args:
        request: Request for a whole page.
        conversion: The event.
        items: Products the event is about.
        value: Value of the event; defaults to the items' total.
        email: Address the visitor just entered; sent hashed and only by the server.
        event_id: Deduplication id; random when empty.

    Returns:
        The browser's copy, for the template context as conversion. None for staff,
        while every pixel is off, and on a page whose address carries a secret token.
    """
    return _report(
        request,
        conversion,
        items=items,
        value=value,
        email=email,
        event_id=event_id,
        is_sent=not _is_prefetch(request),
    )


def track_conversion(
    request: HttpRequest,
    response: HttpResponse,
    conversion: Conversion,
    *,
    items: Iterable[Item] = (),
    value: Decimal | None = None,
    email: str = "",
) -> None:
    """Report an event that occurs in an htmx request, such as a cart add.

    With ads consent, queues the server's copy for each enabled platform on commit. Adds
    the browser's copy to the response as an htmx trigger under the same id, so each
    platform counts the event once. The response is unchanged for staff, while every
    pixel is off, and on a page whose address carries a secret token.

    Args:
        request: The htmx request.
        response: Response to it; modified in place.
        conversion: The event.
        items: Products the event is about.
        value: Value of the event; defaults to the items' total.
        email: Address the visitor just entered; sent hashed and only by the server.
    """
    event = _report(
        request, conversion, items=items, value=value, email=email, event_id=""
    )
    if event is None:
        return
    triggers = json.loads(response.get("HX-Trigger", "{}"))
    events = triggers.get(TRACK_TRIGGER, {}).get("events", [])
    add_trigger(response, TRACK_TRIGGER, {"events": [*events, event]})


def _is_prefetch(request: HttpRequest) -> bool:
    """Return whether the browser is prefetching the page."""
    return request.headers.get("Sec-Purpose", "").startswith("prefetch")


def _report(
    request: HttpRequest,
    conversion: Conversion,
    *,
    items: Iterable[Item],
    value: Decimal | None,
    email: str,
    event_id: str,
    is_sent: bool = True,
) -> dict[str, Any] | None:
    """Queue the server's copy if is_sent and consented; return the browser's."""
    enabled = platforms()
    user = getattr(request, "user", None)
    if not enabled or user is None or user.is_staff:
        return None
    items = tuple(items)
    if value is None and items:
        value = sum((item.price * item.quantity for item in items), ZERO)
    path = _page_path(request)
    is_private = _is_private(path)
    event = ConversionEvent(
        name=conversion,
        id=event_id or uuid4().hex,
        time=int(time.time()),
        url=absolute_url(reverse("shop:home") if is_private else path),
        person=read_visitor(request, email=email) or Person(),
        items=items,
        value=value,
        currency=settings.STORE_CURRENCY,
    )
    if is_sent and has_ads_consent(request):
        for platform in enabled:
            enqueue_on_commit(
                send_conversion_task, platform=platform, event=event.to_payload()
            )
    if is_private:
        return None
    return {
        "id": event.id,
        META: event.name,
        TIKTOK: TIKTOK_NAMES.get(conversion, event.name),
        PINTEREST: PINTEREST_NAMES[conversion].replace("_", ""),
        "contents": [
            {
                "id": item.sku,
                "name": item.name,
                "quantity": item.quantity,
                "price": float(item.price),
            }
            for item in items
        ],
        "value": None if value is None else float(value),
        "currency": event.currency,
    }


def _page_path(request: HttpRequest) -> str:
    """Return the current page's path and query without the search text.

    An htmx request resolves to the page that made it, not to the requested address.
    """
    parts = urlsplit(request.headers.get("HX-Current-URL") or request.get_full_path())
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
            if key != SEARCH_PARAMETER
        ]
    )
    return f"{parts.path}?{query}" if query else parts.path


def _is_private(path: str) -> bool:
    """Return whether path carries a secret token or matches no URL pattern."""
    try:
        match = resolve(urlsplit(path).path)
    except Resolver404:
        return True
    return "token" in match.kwargs


def _client_ip(request: HttpRequest) -> str:
    """Return the client IP address from the proxy header, or "" when malformed."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    address = forwarded or request.META.get("REMOTE_ADDR", "")
    try:
        return str(ip_address(address))
    except ValueError:
        return ""


def _click_id(request: HttpRequest) -> str:
    """Return Meta's click id from the _fbc cookie, else built from ?fbclid=."""
    cookie = request.COOKIES.get("_fbc", "")
    click = request.GET.get("fbclid", "")
    if cookie or not click:
        return cookie
    return f"fb.1.{int(time.time() * 1000)}.{click}"
