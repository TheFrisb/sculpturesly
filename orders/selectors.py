from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Max, Prefetch

from catalog.models import AttributeValue
from catalog.selectors import MATERIAL_SLUG
from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine
from shipping.models import ShippingRate


@dataclass(frozen=True, slots=True)
class OrderDetail:
    """What an order page shows: lines, shipments, history, deadline and delivery.

    payment_due_at is when an unpaid order is canceled and its stock released; None
    once the order is paid or canceled. The delivery days are those of the
    slowest shipment to the order's country; None when nothing ships or its
    rates are gone.
    """

    order: Order
    lines: list[OrderLine]
    fulfillments: list[Fulfillment]
    events: list[OrderEvent]
    payment_due_at: datetime | None
    min_delivery_days: int | None
    max_delivery_days: int | None


def get_order_detail(*, order: Order) -> OrderDetail:
    """Collect an order's lines, fulfillments, events and delivery days.

    Use in the order view once the order is loaded and checked to belong to the
    visitor; seven queries, one more when the shipping address is not loaded.

    Args:
        order: Order to show; load shipping_address to save a query.

    Returns:
        An OrderDetail whose lines have their variant and product loaded, with
        the product's images and its material values as materials; a line whose
        variant was deleted has none. Fulfillments have their lines prefetched,
        each with its order line loaded; events run newest first.
    """
    lines = list(
        OrderLine.objects.filter(order=order)
        .select_related("variant__product")
        .prefetch_related(
            "variant__product__images",
            Prefetch(
                "variant__product__attribute_values",
                queryset=AttributeValue.objects.filter(attribute__slug=MATERIAL_SLUG),
                to_attr="materials",
            ),
        )
        .order_by("pk")
    )
    fulfillments = list(
        Fulfillment.objects.filter(order=order).prefetch_related(
            Prefetch(
                "lines",
                queryset=FulfillmentLine.objects.select_related("order_line"),
            )
        )
    )
    events = list(OrderEvent.objects.filter(order=order).order_by("-created_at", "-pk"))
    is_awaiting_payment = (
        order.status == Order.Status.UNCONFIRMED
        and order.payment_status == Order.PaymentStatus.UNPAID
    )
    days = ShippingRate.objects.filter(
        method__in=[
            fulfillment.shipping_method_id
            for fulfillment in fulfillments
            if fulfillment.shipping_method_id is not None
        ],
        country=order.shipping_address.country if order.shipping_address else "",
    ).aggregate(min_days=Max("min_delivery_days"), max_days=Max("max_delivery_days"))
    return OrderDetail(
        order=order,
        lines=lines,
        fulfillments=fulfillments,
        events=events,
        payment_due_at=(
            order.created_at + timedelta(hours=settings.ORDER_UNPAID_TTL_HOURS)
            if is_awaiting_payment
            else None
        ),
        min_delivery_days=days["min_days"],
        max_delivery_days=days["max_days"],
    )
