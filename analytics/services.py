import logging
from uuid import NAMESPACE_URL, uuid5

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from analytics import meta, tiktok
from analytics.conversions import (
    META,
    TIKTOK,
    Conversion,
    ConversionEvent,
    Item,
    Person,
    hash_details,
    platforms,
)
from analytics.events import Event
from analytics.models import OrderVisitor
from analytics.posthog import send_event
from common.seo import absolute_url
from orders.models import Order, OrderEvent, OrderLine

logger = logging.getLogger(__name__)

SENDERS = {META: meta.send_event, TIKTOK: tiktok.send_event}


def remember_order_visitor(
    *,
    order: Order,
    distinct_id: str = "",
    session_id: str = "",
    person: Person | None = None,
) -> None:
    """Keep what ties order to the browser that placed it, for its purchase events.

    The PostHog ids are kept when there is a distinct id, which is the case once
    the visitor accepts statistics, and only while POSTHOG_ENABLED is on. The
    browser's address, name and pixel cookies are kept when person is given.
    Nothing is stored when neither applies.

    Args:
        order: The order just placed.
        distinct_id: The browser's PostHog visitor id; empty when unknown.
        session_id: The browser's PostHog session id; empty when unknown.
        person: The visitor as the ad platforms match them; None unless they
            allowed ad measurement.
    """
    kept: dict[str, object] = {}
    if settings.POSTHOG_ENABLED and distinct_id:
        kept |= {"distinct_id": distinct_id[:200], "session_id": session_id[:64]}
    if person is not None:
        kept |= {
            "has_ads_consent": True,
            "ip_address": person.ip or None,
            "user_agent": person.user_agent[:500],
            "fbp": person.fbp[:200],
            "fbc": person.fbc[:500],
            "ttp": person.ttp[:200],
            "ttclid": person.ttclid[:500],
        }
    if kept:
        OrderVisitor.objects.update_or_create(order=order, defaults=kept)


def forget_order_visitor(*, order: Order) -> None:
    """Erase what was kept about the browser that placed order for the ad platforms.

    The browser's address, name and pixel cookies go, and with them the leave to
    report the order's purchase. The PostHog ids stay.

    Args:
        order: Order whose purchase was reported, or that will not be paid.
    """
    OrderVisitor.objects.filter(order=order).update(
        has_ads_consent=False,
        ip_address=None,
        user_agent="",
        fbp="",
        fbc="",
        ttp="",
        ttclid="",
        last_updated_at=timezone.now(),
    )


def capture_purchase(*, order: Order) -> None:
    """Report a paid order to PostHog as a purchase_completed event.

    The event joins the visitor who placed the order when their PostHog ids were
    kept; otherwise it is anonymous, under an id derived from the order. It
    carries amounts and the pieces bought, and no name, email or address. Reporting
    the same order again does not count it twice. Nothing is sent while
    POSTHOG_ENABLED is off.

    Args:
        order: A paid order.

    Raises:
        OSError: when PostHog cannot be reached or refuses the event.
    """
    if not settings.POSTHOG_ENABLED:
        return
    paid = OrderEvent.objects.filter(order=order, kind=OrderEvent.Kind.PAID).earliest(
        "created_at"
    )
    visitor = OrderVisitor.objects.filter(order=order).exclude(distinct_id="").first()
    properties = {
        "order_number": order.pk,
        "revenue": float(order.total),
        "currency": order.currency,
        "subtotal": float(order.subtotal),
        "shipping": float(order.shipping_price),
        "discount": float(order.discount_amount),
        "discount_code": order.discount_code,
        "products": [
            {
                "sku": line.sku,
                "name": line.product_name,
                "quantity": line.quantity,
                "price": float(line.unit_price),
            }
            for line in OrderLine.objects.filter(order=order)
        ],
    }
    if visitor is None:
        properties["$process_person_profile"] = False
    elif visitor.session_id:
        properties["$session_id"] = visitor.session_id
    send_event(
        event=Event.PURCHASE_COMPLETED,
        distinct_id=visitor.distinct_id
        if visitor
        else str(uuid5(NAMESPACE_URL, f"visitor:{order.token}")),
        properties=properties,
        timestamp=paid.created_at,
        uuid=uuid5(NAMESPACE_URL, f"purchase:{order.token}"),
    )
    logger.info("Purchase of order %s reported to PostHog", order.pk)


def send_conversion(*, platform: str, event: ConversionEvent) -> None:
    """Send one event to one ad platform; nothing while its pixel is off.

    Args:
        platform: A key of SENDERS.
        event: The event to send.

    Raises:
        KeyError: when platform is not a key of SENDERS.
        OSError: when the platform cannot be reached or refuses the event.
    """
    SENDERS[platform](event=event)


def report_purchase(*, order: Order) -> None:
    """Report a paid order to the ad platforms as a Purchase event.

    Only the order of a visitor who allowed ad measurement is reported, to each
    platform whose pixel is on. The event carries the total paid, the pieces by
    SKU, and the customer's email, phone, name, city, postcode and country as
    hashes, with the browser's address, name and pixel cookies kept at checkout.
    Those are erased once every platform has the event, so reporting the same
    order again sends nothing. The page named is the checkout, never the order's
    own address.

    Args:
        order: A paid order.

    Raises:
        OSError: when a platform cannot be reached or refuses the event; what
            was kept stays, and the platforms count a repeated event once.
    """
    enabled = platforms()
    visitor = OrderVisitor.objects.filter(order=order, has_ads_consent=True).first()
    if not enabled or visitor is None:
        return
    paid = OrderEvent.objects.filter(order=order, kind=OrderEvent.Kind.PAID).earliest(
        "created_at"
    )
    address = order.billing_address or order.shipping_address
    details = hash_details(
        email=order.email,
        phone=address.phone if address else "",
        first_name=address.first_name if address else "",
        last_name=address.last_name if address else "",
        city=address.city if address else "",
        postal_code=address.postal_code if address else "",
        country=address.country if address else "",
        external_id=str(order.user_id) if order.user_id else "",
    )
    event = ConversionEvent(
        name=Conversion.PURCHASE,
        id=str(uuid5(NAMESPACE_URL, f"purchase:{order.token}")),
        time=int(paid.created_at.timestamp()),
        url=absolute_url(reverse("checkout:checkout")),
        person=Person(
            ip=visitor.ip_address or "",
            user_agent=visitor.user_agent,
            fbp=visitor.fbp,
            fbc=visitor.fbc,
            ttp=visitor.ttp,
            ttclid=visitor.ttclid,
            **details,
        ),
        items=tuple(
            Item(
                sku=line.sku,
                name=line.product_name,
                quantity=line.quantity,
                price=line.unit_price,
            )
            for line in OrderLine.objects.filter(order=order)
        ),
        value=order.total,
        currency=order.currency,
        order_id=str(order.pk),
    )
    for platform in enabled:
        send_conversion(platform=platform, event=event)
    forget_order_visitor(order=order)
    logger.info("Purchase of order %s reported to %s", order.pk, " and ".join(enabled))
