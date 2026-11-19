from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Prefetch

from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine


@dataclass(frozen=True, slots=True)
class OrderDetail:
    """What an order page shows: lines, shipments, history and the payment deadline.

    payment_due_at is when an unpaid order is canceled and its stock released; None
    once the order is paid or canceled.
    """

    order: Order
    lines: list[OrderLine]
    fulfillments: list[Fulfillment]
    events: list[OrderEvent]
    payment_due_at: datetime | None


def get_order_detail(*, order: Order) -> OrderDetail:
    """Collect an order's lines, fulfillments and events in four queries.

    Use in the order view once the order is loaded and checked to belong to the
    visitor.

    Args:
        order: Order to show.

    Returns:
        An OrderDetail whose fulfillments have their lines prefetched, each with
        its order line loaded; events run newest first.
    """
    lines = list(OrderLine.objects.filter(order=order))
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
    )
