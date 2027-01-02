from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from django.conf import settings
from django.db.models import Max, QuerySet

from accounts.models import User
from catalog.selectors import prefetch_materials
from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine
from shipping.models import ShippingRate

ARRIVED_STATUSES = frozenset(
    {Fulfillment.Status.DELIVERED, Fulfillment.Status.RETURNED}
)
WITHDRAWAL_MESSAGE = "Customer withdrew from the contract online."
SHIPPABLE_PAYMENT_STATUSES = frozenset(
    {Order.PaymentStatus.PAID, Order.PaymentStatus.PARTIALLY_REFUNDED}
)


def abandoned_after() -> timedelta:
    """Return the minimum age at which an unpaid order can be canceled as abandoned.

    Equals PAYMENT_CHECKOUT_TTL_MINUTES plus ORDER_ABANDONED_GRACE_MINUTES.
    """
    return timedelta(
        minutes=settings.PAYMENT_CHECKOUT_TTL_MINUTES
        + settings.ORDER_ABANDONED_GRACE_MINUTES
    )


class OrderStage(StrEnum):
    """Customer-facing progress of an order."""

    AWAITING_PAYMENT = "awaiting_payment"
    PREPARING = "preparing"
    PARTLY_SHIPPED = "partly_shipped"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELED = "canceled"


@dataclass(frozen=True, slots=True)
class ParcelItem:
    """Units of one order line in a parcel, with their total price."""

    line: OrderLine
    quantity: int
    total: Decimal


@dataclass(frozen=True, slots=True)
class Parcel:
    """A fulfillment that is not canceled, with its order lines."""

    fulfillment: Fulfillment
    items: list[ParcelItem]


@dataclass(frozen=True, slots=True)
class OrderDetail:
    """Order page data: lines, parcels, progress, payment deadline and delivery days.

    payment_due_at is the earliest time the unpaid-order sweep may cancel the order;
    None unless it is unconfirmed and unpaid. shipped_at is when the first parcel
    shipped; delivered_at is the last delivery, None until every parcel has arrived.
    The delivery days are those of the slowest shipment to the order's country; None
    when nothing ships or no rate exists. is_agreed tells that they come from a quote.
    """

    order: Order
    lines: list[OrderLine]
    parcels: list[Parcel]
    stage: OrderStage
    piece_count: int
    shipped_count: int
    package_count: int
    paid_at: datetime | None
    shipped_at: datetime | None
    delivered_at: datetime | None
    payment_due_at: datetime | None
    min_delivery_days: int | None
    max_delivery_days: int | None
    is_agreed: bool = False


def list_account_orders(*, user: User) -> QuerySet[Order]:
    """Return the user's orders, newest first, without those canceled unpaid.

    Returns:
        An unevaluated queryset with shipping_address loaded.
    """
    return (
        Order.objects.filter(user=user)
        .exclude(
            status=Order.Status.CANCELED, payment_status=Order.PaymentStatus.UNPAID
        )
        .select_related("shipping_address")
    )


def get_order_detail(*, order: Order) -> OrderDetail:
    """Return the OrderDetail of one order; see get_order_details.

    Args:
        order: Load shipping_address to save a query.
    """
    return get_order_details(orders=[order])[0]


def get_order_details(
    *, orders: Sequence[Order], with_materials: bool = True
) -> list[OrderDetail]:
    """Return the lines, parcels, progress and delivery days of several orders.

    Args:
        orders: Load shipping_address to save a query per order.
        with_materials: Load the material values, which a list of orders does not show.

    Returns:
        One OrderDetail per order, in the same order. Lines have their variant,
        product and product images loaded, and the product's material values as
        materials; the variant is None if it was deleted. Parcels exclude canceled
        fulfillments, and their items reference the same line instances.
    """
    if not orders:
        return []
    lines_by_order: defaultdict[int, list[OrderLine]] = defaultdict(list)
    for line in (
        OrderLine.objects.filter(order__in=orders)
        .select_related("variant__product")
        .prefetch_related(
            "variant__product__images",
            *([prefetch_materials("variant__product__")] if with_materials else []),
        )
        .order_by("pk")
    ):
        lines_by_order[line.order_id].append(line)
    fulfillments = list(
        Fulfillment.objects.filter(order__in=orders)
        .exclude(status=Fulfillment.Status.CANCELED)
        .order_by("pk")
    )
    fulfillments_by_order: defaultdict[int, list[Fulfillment]] = defaultdict(list)
    for fulfillment in fulfillments:
        fulfillments_by_order[fulfillment.order_id].append(fulfillment)
    items_by_fulfillment: defaultdict[int, list[FulfillmentLine]] = defaultdict(list)
    for item in FulfillmentLine.objects.filter(fulfillment__in=fulfillments).order_by(
        "order_line_id"
    ):
        items_by_fulfillment[item.fulfillment_id].append(item)
    paid_at: dict[int, datetime] = {}
    delivered_at: dict[int, datetime] = {}
    for event in OrderEvent.objects.filter(
        order__in=orders,
        kind__in=[OrderEvent.Kind.PAID, OrderEvent.Kind.FULFILLMENT_DELIVERED],
    ).order_by("created_at", "pk"):
        if event.kind == OrderEvent.Kind.PAID:
            paid_at.setdefault(event.order_id, event.created_at)
        else:
            delivered_at[event.order_id] = event.created_at
    days = _delivery_days(orders=orders, fulfillments=fulfillments)
    details = []
    for order in orders:
        lines = lines_by_order[order.pk]
        parcels = _parcels(
            lines=lines,
            fulfillments=fulfillments_by_order[order.pk],
            items=items_by_fulfillment,
        )
        stage = _stage(order=order, parcels=parcels)
        country = order.shipping_address.country if order.shipping_address else ""
        agreed = [
            (parcel.fulfillment.agreed_min_days, parcel.fulfillment.agreed_max_days)
            for parcel in parcels
            if parcel.fulfillment.agreed_min_days is not None
            and parcel.fulfillment.agreed_max_days is not None
        ]
        quoted = agreed + [
            days[(parcel.fulfillment.shipping_method_id, country)]
            for parcel in parcels
            if (parcel.fulfillment.shipping_method_id, country) in days
        ]
        details.append(
            OrderDetail(
                order=order,
                lines=lines,
                parcels=parcels,
                stage=stage,
                piece_count=sum(line.quantity for line in lines),
                shipped_count=sum(line.quantity_fulfilled for line in lines),
                package_count=sum(
                    parcel.fulfillment.package_count for parcel in parcels
                ),
                paid_at=paid_at.get(order.pk),
                shipped_at=min(
                    (
                        parcel.fulfillment.shipped_at
                        for parcel in parcels
                        if parcel.fulfillment.shipped_at is not None
                    ),
                    default=None,
                ),
                delivered_at=(
                    delivered_at.get(order.pk)
                    if stage == OrderStage.DELIVERED
                    else None
                ),
                payment_due_at=(
                    order.created_at + abandoned_after()
                    if order.status == Order.Status.UNCONFIRMED
                    and order.payment_status == Order.PaymentStatus.UNPAID
                    else None
                ),
                min_delivery_days=max((low for low, _ in quoted), default=None),
                max_delivery_days=max((high for _, high in quoted), default=None),
                is_agreed=bool(agreed),
            )
        )
    return details


def next_fulfillment_status(*, fulfillment: Fulfillment) -> str | None:
    """Return the next status a fulfillment can move to, if any.

    Args:
        fulfillment: Load order to save a query.

    Returns:
        DELIVERED for a shipped fulfillment, SHIPPED for a pending one whose order is
        paid and not canceled, else None.
    """
    if fulfillment.status == Fulfillment.Status.SHIPPED:
        return Fulfillment.Status.DELIVERED
    if fulfillment.status != Fulfillment.Status.PENDING:
        return None
    order = fulfillment.order
    if (
        order.status == Order.Status.CANCELED
        or order.payment_status not in SHIPPABLE_PAYMENT_STATUSES
    ):
        return None
    return Fulfillment.Status.SHIPPED


def _parcels(
    *,
    lines: list[OrderLine],
    fulfillments: list[Fulfillment],
    items: Mapping[int, list[FulfillmentLine]],
) -> list[Parcel]:
    """Pair each fulfillment with its already loaded order lines."""
    lines_by_id = {line.pk: line for line in lines}
    return [
        Parcel(
            fulfillment=fulfillment,
            items=[
                ParcelItem(
                    line=lines_by_id[item.order_line_id],
                    quantity=item.quantity,
                    total=item.quantity * lines_by_id[item.order_line_id].unit_price,
                )
                for item in items.get(fulfillment.pk, [])
            ],
        )
        for fulfillment in fulfillments
    ]


def _stage(*, order: Order, parcels: list[Parcel]) -> OrderStage:
    if order.status == Order.Status.CANCELED:
        return OrderStage.CANCELED
    if order.status == Order.Status.UNCONFIRMED:
        return OrderStage.AWAITING_PAYMENT
    statuses = {parcel.fulfillment.status for parcel in parcels}
    if statuses <= ARRIVED_STATUSES:
        return OrderStage.DELIVERED
    if Fulfillment.Status.PENDING not in statuses:
        return OrderStage.SHIPPED
    if statuses != {Fulfillment.Status.PENDING}:
        return OrderStage.PARTLY_SHIPPED
    return OrderStage.PREPARING


def _delivery_days(
    *, orders: Sequence[Order], fulfillments: list[Fulfillment]
) -> dict[tuple[int | None, str], tuple[int, int]]:
    """Return the slowest delivery days per shipping method and country."""
    methods = {
        fulfillment.shipping_method_id
        for fulfillment in fulfillments
        if fulfillment.shipping_method_id is not None
    }
    countries = {
        order.shipping_address.country for order in orders if order.shipping_address
    }
    if not methods or not countries:
        return {}
    rows = (
        ShippingRate.objects.filter(method__in=methods, country__in=countries)
        .values("method", "country")
        .annotate(min_days=Max("min_delivery_days"), max_days=Max("max_delivery_days"))
        .order_by()
    )
    return {
        (row["method"], row["country"]): (row["min_days"], row["max_days"])
        for row in rows
    }
