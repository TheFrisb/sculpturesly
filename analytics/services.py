import logging
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet
from django.urls import reverse
from django.utils import timezone

from analytics import meta, pinterest, tasks, tiktok
from analytics.conversions import (
    META,
    PINTEREST,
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
from common.tasks import enqueue_on_commit
from orders.models import Order, OrderEvent, OrderLine

logger = logging.getLogger(__name__)

SENDERS = {
    META: meta.send_event,
    TIKTOK: tiktok.send_event,
    PINTEREST: pinterest.send_event,
}
CAMPAIGN_FIELDS = ("utm_source", "utm_medium", "utm_campaign", "referrer")
REPORT_WINDOW = timedelta(days=7)
REPORT_RETRY_AFTER = timedelta(hours=3)


def remember_order_visitor(
    *,
    order: Order,
    distinct_id: str = "",
    session_id: str = "",
    person: Person | None = None,
    campaign: Mapping[str, str] | None = None,
) -> None:
    """Store the browser data needed to report the order's purchase.

    PostHog ids are stored only with a distinct_id and while POSTHOG_ENABLED is on; ad
    data only with person, along with the platforms enabled now, which the consent
    covers. Creates no row when there is nothing to store.

    Args:
        order: The order just placed.
        distinct_id: PostHog visitor id; empty when unknown.
        session_id: PostHog session id; empty when unknown.
        person: Visitor data from read_visitor; None without ads consent.
        campaign: Result of analytics.campaigns.get_campaign.
    """
    kept: dict[str, object] = {}
    if settings.POSTHOG_ENABLED and distinct_id:
        kept |= {"distinct_id": distinct_id[:200], "session_id": session_id[:64]}
    if person is not None:
        kept |= {
            "has_ads_consent": True,
            "ads_platforms": sorted(platforms()),
            "ip_address": person.ip or None,
            "user_agent": person.user_agent[:500],
            "fbp": person.fbp[:200],
            "fbc": person.fbc[:500],
            "ttp": person.ttp[:200],
            "ttclid": person.ttclid[:500],
            "epik": person.epik[:500],
        }
    kept |= {
        field: (campaign or {})[field]
        for field in CAMPAIGN_FIELDS
        if (campaign or {}).get(field)
    }
    if kept:
        OrderVisitor.objects.update_or_create(order=order, defaults=kept)


def forget_order_visitor(*, order: Order) -> None:
    """Erase the order's ad data and its permission to report the purchase.

    The PostHog ids and campaign fields are kept.
    """
    _forget(OrderVisitor.objects.filter(order=order))


def queue_purchase_reports(*, order: Order) -> None:
    """Queue the order's purchase for PostHog and each ad platform on commit.

    Uses one task per service so that failures are independent. Includes only enabled
    platforms that the visitor allowed.

    Args:
        order: An order just marked paid.
    """
    enqueue_on_commit(tasks.capture_purchase_task, order_id=order.pk)
    visitor = OrderVisitor.objects.filter(order=order, has_ads_consent=True).first()
    for platform in _report_platforms(visitor=visitor):
        enqueue_on_commit(
            tasks.report_purchase_task, order_id=order.pk, platform=platform
        )


def report_due_purchases() -> int:
    """Erase expired ad data and requeue purchases that platforms still lack.

    Ad data is erased REPORT_WINDOW after it was stored, the oldest event the platforms
    accept. A paid order whose data is older than REPORT_RETRY_AFTER is requeued once,
    tracked by report_retried_at.

    Returns:
        The number of reports queued.
    """
    now = timezone.now()
    forgotten = _forget(
        OrderVisitor.objects.filter(
            has_ads_consent=True, created_at__lt=now - REPORT_WINDOW
        )
    )
    paid = OrderEvent.objects.filter(order=OuterRef("order"), kind=OrderEvent.Kind.PAID)
    due = list(
        OrderVisitor.objects.filter(
            Exists(paid),
            has_ads_consent=True,
            report_retried_at=None,
            created_at__lt=now - REPORT_RETRY_AFTER,
        )
    )
    queued = 0
    with transaction.atomic():
        for visitor in due:
            for platform in _report_platforms(visitor=visitor):
                enqueue_on_commit(
                    tasks.report_purchase_task,
                    order_id=visitor.order_id,
                    platform=platform,
                )
                queued += 1
        OrderVisitor.objects.filter(pk__in=[visitor.pk for visitor in due]).update(
            report_retried_at=now
        )
    if forgotten or queued:
        logger.info(
            "Visitors forgotten: %s; purchase reports queued again: %s",
            forgotten,
            queued,
        )
    return queued


def queue_order_placed(*, order: Order) -> None:
    """Queue the order_placed event for PostHog on commit.

    Call after remember_order_visitor, so the event has the visitor's PostHog ids.
    """
    enqueue_on_commit(tasks.capture_order_placed_task, order_id=order.pk)


def capture_order_placed(*, order: Order) -> None:
    """Report a placed order to PostHog as an order_placed event.

    Carries amounts and counts, no personal data. Idempotent through a uuid derived from
    the order token. Does nothing while POSTHOG_ENABLED is off.

    Raises:
        OSError: when PostHog cannot be reached or refuses the event.
    """
    if not settings.POSTHOG_ENABLED:
        return
    distinct_id, properties = _order_visitor(order=order)
    lines = OrderLine.objects.filter(order=order)
    send_event(
        event=Event.ORDER_PLACED,
        distinct_id=distinct_id,
        properties={
            **properties,
            "order_number": order.pk,
            "value": float(order.total),
            "currency": order.currency,
            "pieces": sum(line.quantity for line in lines),
            "has_discount": bool(order.discount_code),
        },
        timestamp=order.created_at,
        uuid=uuid5(NAMESPACE_URL, f"placed:{order.token}"),
    )
    logger.info("Placing of order %s reported to PostHog", order.pk)


def capture_purchase(*, order: Order) -> None:
    """Report a paid order to PostHog as a purchase_completed event.

    Uses the visitor's stored PostHog id, else an anonymous id derived from the order.
    Carries amounts and products, no name, email or address. Idempotent through a uuid
    derived from the order token. Does nothing while POSTHOG_ENABLED is off.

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
    distinct_id, properties = _order_visitor(order=order)
    properties |= {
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
    send_event(
        event=Event.PURCHASE_COMPLETED,
        distinct_id=distinct_id,
        properties=properties,
        timestamp=paid.created_at,
        uuid=uuid5(NAMESPACE_URL, f"purchase:{order.token}"),
    )
    logger.info("Purchase of order %s reported to PostHog", order.pk)


def capture_refund(*, order: Order, amount: Decimal, total_refunded: Decimal) -> None:
    """Report a refund to PostHog as an order_refunded event.

    The amount is sent as negative revenue, so PostHog's revenue is net of refunds. The
    uuid derives from the order token and total_refunded. Does nothing while
    POSTHOG_ENABLED is off.

    Args:
        order: A refunded or partially refunded order.
        amount: Amount of this refund.
        total_refunded: Cumulative amount refunded on the order, this refund included;
            distinguishes the order's refunds from each other.

    Raises:
        OSError: when PostHog cannot be reached or refuses the event.
    """
    if not settings.POSTHOG_ENABLED:
        return
    refunded = (
        OrderEvent.objects.filter(order=order, kind=OrderEvent.Kind.REFUNDED)
        .order_by("-created_at")
        .first()
    )
    distinct_id, properties = _order_visitor(order=order)
    properties |= {
        "order_number": order.pk,
        "revenue": -float(amount),
        "currency": order.currency,
        "refunded_total": float(total_refunded),
        "is_full_refund": total_refunded >= order.total,
    }
    send_event(
        event=Event.ORDER_REFUNDED,
        distinct_id=distinct_id,
        properties=properties,
        timestamp=refunded.created_at if refunded else timezone.now(),
        uuid=uuid5(NAMESPACE_URL, f"refund:{order.token}:{total_refunded}"),
    )
    logger.info("Refund of order %s reported to PostHog", order.pk)


def send_conversion(*, platform: str, event: ConversionEvent) -> None:
    """Send one event to one ad platform; does nothing while its pixel is off.

    Args:
        platform: A key of SENDERS.
        event: The event to send.

    Raises:
        KeyError: when platform is not a key of SENDERS.
        OSError: when the platform cannot be reached or refuses the event.
    """
    SENDERS[platform](event=event)


def report_purchase(*, order: Order, platform: str) -> None:
    """Report a paid order to one ad platform as a Purchase event.

    Does nothing unless the visitor allowed the platform, its pixel is on and it lacks
    the purchase. Customer details are sent as hashes; the IP address, user agent and
    cookie values are sent raw and erased once every allowed platform has the event. The
    event URL is the checkout, because the order's own address carries a secret token.

    Args:
        order: A paid order.
        platform: A key of SENDERS.

    Raises:
        OSError: when the platform cannot be reached or refuses the event. The stored
            data is kept, and the fixed event id makes a retry safe.
    """
    visitor = OrderVisitor.objects.filter(order=order, has_ads_consent=True).first()
    if visitor is None or platform not in _report_platforms(visitor=visitor):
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
            epik=visitor.epik,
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
    send_conversion(platform=platform, event=event)
    with transaction.atomic():
        visitor = OrderVisitor.objects.select_for_update().get(pk=visitor.pk)
        visitor.reported_platforms = sorted({*visitor.reported_platforms, platform})
        visitor.save(update_fields=["reported_platforms", "last_updated_at"])
        if not _report_platforms(visitor=visitor):
            forget_order_visitor(order=order)
    logger.info("Purchase of order %s reported to %s", order.pk, platform)


def _order_visitor(*, order: Order) -> tuple[str, dict[str, Any]]:
    """Return the PostHog distinct id and shared properties of an order's events.

    Without a stored PostHog id, the distinct id is derived from the order and person
    profiles are disabled.
    """
    visitor = OrderVisitor.objects.filter(order=order).first()
    properties: dict[str, Any] = {
        field: value
        for field in CAMPAIGN_FIELDS
        if (value := getattr(visitor, field, ""))
    }
    if visitor is None or not visitor.distinct_id:
        properties["$process_person_profile"] = False
        return str(uuid5(NAMESPACE_URL, f"visitor:{order.token}")), properties
    if visitor.session_id:
        properties["$session_id"] = visitor.session_id
    return visitor.distinct_id, properties


def _report_platforms(*, visitor: OrderVisitor | None) -> set[str]:
    """Return the enabled platforms the visitor allowed that lack the purchase."""
    if visitor is None:
        return set()
    allowed = set(visitor.ads_platforms) & set(platforms())
    return allowed - set(visitor.reported_platforms)


def _forget(visitors: QuerySet[OrderVisitor]) -> int:
    """Erase the visitors' ad data and reporting permission; return the count."""
    return visitors.update(
        has_ads_consent=False,
        ip_address=None,
        user_agent="",
        fbp="",
        fbc="",
        ttp="",
        ttclid="",
        epik="",
        last_updated_at=timezone.now(),
    )
