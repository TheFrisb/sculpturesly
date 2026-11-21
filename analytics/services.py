import logging
from uuid import NAMESPACE_URL, uuid5

from django.conf import settings

from analytics.events import Event
from analytics.models import OrderVisitor
from analytics.posthog import send_event
from orders.models import Order, OrderEvent, OrderLine

logger = logging.getLogger(__name__)


def remember_order_visitor(
    *, order: Order, distinct_id: str, session_id: str = ""
) -> None:
    """Keep the PostHog ids of the browser that placed order, for its purchase event.

    Nothing is kept without a distinct id, which is the case until the visitor
    accepts analytics cookies, or while POSTHOG_ENABLED is off.

    Args:
        order: The order just placed.
        distinct_id: The browser's PostHog visitor id; empty when unknown.
        session_id: The browser's PostHog session id; empty when unknown.
    """
    if not settings.POSTHOG_ENABLED or not distinct_id:
        return
    OrderVisitor.objects.update_or_create(
        order=order,
        defaults={"distinct_id": distinct_id[:200], "session_id": session_id[:64]},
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
    visitor = OrderVisitor.objects.filter(order=order).first()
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
