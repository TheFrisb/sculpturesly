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
    """Return the banner's name for the ads choice: ads, then the platforms on.

    Such as ads-meta-pinterest. An answer holds for the platforms it named, so
    switching another platform on asks every visitor again.
    """
    return "-".join([ADS_PURPOSE, *sorted(platforms())])


def has_ads_consent(request: HttpRequest) -> bool:
    """Tell whether the visitor allowed ad measurement by the platforms now on."""
    return has_consent(request, ads_purpose())


def has_consent(request: HttpRequest, purpose: str) -> bool:
    """Tell whether the visitor allowed purpose, such as "ads", in the banner."""
    return purpose in request.COOKIES.get(CONSENT_COOKIE, "").split(".")


def get_pixel_settings(request: HttpRequest) -> dict[str, Any] | None:
    """Return what the browser needs to run the ad pixels on a public page.

    Returns:
        The id of each pixel or tag that is on, under meta, tiktok and pinterest,
        the banner's name for the ads choice under purpose, and for a signed-in
        customer match, the hashes of their email and of their id. None for
        staff, for a request refused before its user was read, and while every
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
    """Describe the visitor behind request the way the ad platforms match them.

    Args:
        request: The current request.
        email: Address the visitor just gave, such as in a form; a signed-in
            customer's own address is used when empty.

    Returns:
        The browser's address, name and pixel cookies, with the email, the name
        and the id of a signed-in customer as hashes. None for staff, while both
        pixels are off, and unless the visitor allowed ad measurement.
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
    """Describe a variant for an event; the variant needs its product loaded."""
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
    """Report an event that happens as a page opens, such as a product viewed.

    The server's copy goes to each ad platform by a task, only for a visitor who
    allowed ad measurement. The browser's copy is returned for the page's
    context, where base.html prints it and the pixels report it under the same
    id once the visitor allows them, so each platform counts the event once. A
    page the browser only prefetches sends no server copy, since the visitor
    may never open it.

    Args:
        request: Request for a whole page.
        conversion: The event.
        items: Pieces the event is about.
        value: Amount the event is worth; the items' total when None.
        email: Address the visitor just gave; never put in the page.
        event_id: Id for the event, so the platforms count a repeat of it once;
            a new random one when empty.

    Returns:
        The event for the template context as conversion. None for staff, on a
        page whose address carries a secret token, and while every pixel is off.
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
    """Report an event that happens on a page already open, such as a cart add.

    The server's copy goes to each ad platform by a task, only for a visitor who
    allowed ad measurement. The browser's copy rides on the response as an htmx
    trigger and the pixels report it under the same id, so each platform counts
    the event once. Nothing is added for staff, on a page whose address carries
    a secret token, and while every pixel is off.

    Args:
        request: The htmx request.
        response: Response to it.
        conversion: The event.
        items: Pieces the event is about.
        value: Amount the event is worth; the items' total when None.
        email: Address the visitor just gave; never put on the response.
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
    """Tell whether the browser fetches the page ahead of a possible visit."""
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
    """Enqueue the server's copy of an event when is_sent; return the browser's."""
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
    """Return the path and query of the page the visitor is on, without search text.

    For an htmx request that is the page that made it, not the address asked for.
    The q parameter, what a visitor searched for, is left out.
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
    """Tell whether a page's address carries a secret token, or is none of ours."""
    try:
        match = resolve(urlsplit(path).path)
    except Resolver404:
        return True
    return "token" in match.kwargs


def _client_ip(request: HttpRequest) -> str:
    """Return the visitor's address as the proxy reports it, or "" when malformed."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    address = forwarded or request.META.get("REMOTE_ADDR", "")
    try:
        return str(ip_address(address))
    except ValueError:
        return ""


def _click_id(request: HttpRequest) -> str:
    """Return Meta's click id: the pixel's cookie, else one made from ?fbclid=."""
    cookie = request.COOKIES.get("_fbc", "")
    click = request.GET.get("fbclid", "")
    if cookie or not click:
        return cookie
    return f"fb.1.{int(time.time() * 1000)}.{click}"
