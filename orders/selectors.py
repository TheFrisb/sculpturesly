from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from django.conf import settings
from django.db.models import Max, Prefetch, QuerySet

from accounts.models import User
from catalog.models import AttributeValue
from catalog.selectors import MATERIAL_SLUG
from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine
from shipping.models import ShippingRate

ARRIVED_STATUSES = frozenset(
    {Fulfillment.Status.DELIVERED, Fulfillment.Status.RETURNED}
)


class OrderStage(StrEnum):
    """Where an order stands for the customer following it."""

    AWAITING_PAYMENT = "awaiting_payment"
    PREPARING = "preparing"
    PARTLY_SHIPPED = "partly_shipped"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELED = "canceled"


@dataclass(frozen=True, slots=True)
class ParcelItem:
    """Units of one order line that travel in a parcel, and what they cost."""

    line: OrderLine
    quantity: int
    total: Decimal


@dataclass(frozen=True, slots=True)
class Parcel:
    """A fulfillment that is not canceled, with the order lines it carries."""

    fulfillment: Fulfillment
    items: list[ParcelItem]


@dataclass(frozen=True, slots=True)
class OrderDetail:
    """What an order page shows: lines, parcels, progress, deadline and delivery.

    payment_due_at is when an unpaid order is canceled and its stock released; None
    once the order is paid or canceled. paid_at, shipped_at and delivered_at are
    when the payment came in, the first parcel left and the last one arrived; None
    until then. The delivery days are those of the slowest shipment to the order's
    country; None when nothing ships or its rates are gone.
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

    @property
    def is_open(self) -> bool:
        """Tell whether the order is still on its way to the customer."""
        return self.stage not in (OrderStage.DELIVERED, OrderStage.CANCELED)


def list_account_orders(*, user: User) -> QuerySet[Order]:
    """Return the orders a customer's account shows, newest first.

    Use for the account pages; an abandoned checkout, canceled without ever being
    paid, is left out.

    Args:
        user: Signed-in customer.

    Returns:
        An unevaluated queryset with each order's shipping address loaded.
    """
    return (
        Order.objects.filter(user=user)
        .exclude(
            status=Order.Status.CANCELED, payment_status=Order.PaymentStatus.UNPAID
        )
        .select_related("shipping_address")
    )


def get_order_detail(*, order: Order) -> OrderDetail:
    """Collect what one order page shows, as get_order_details does for several.

    Use in an order view once the order is loaded and checked to belong to the
    visitor.

    Args:
        order: Order to show; load shipping_address to save a query.
    """
    return get_order_details(orders=[order])[0]


def get_order_details(*, orders: Sequence[Order]) -> list[OrderDetail]:
    """Collect the lines, parcels, progress and delivery days of several orders.

    Use for pages that show orders; seven queries however many orders there are,
    plus one per order whose shipping address is not loaded.

    Args:
        orders: Orders to show.

    Returns:
        One OrderDetail per order, in the same order. Lines have their variant and
        product loaded, with the product's images and its material values as
        materials; a line whose variant was deleted has none. Parcels hold the
        fulfillments that are not canceled, each item pointing at one of the lines.
    """
    if not orders:
        return []
    lines_by_order: defaultdict[int, list[OrderLine]] = defaultdict(list)
    for line in (
        OrderLine.objects.filter(order__in=orders)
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
        quoted = [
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
                    order.created_at + timedelta(hours=settings.ORDER_UNPAID_TTL_HOURS)
                    if order.status == Order.Status.UNCONFIRMED
                    and order.payment_status == Order.PaymentStatus.UNPAID
                    else None
                ),
                min_delivery_days=max((low for low, _ in quoted), default=None),
                max_delivery_days=max((high for _, high in quoted), default=None),
            )
        )
    return details


def next_fulfillment_status(*, fulfillment: Fulfillment) -> str | None:
    """Return the status a fulfillment can move to next, if any.

    Use to offer staff only the step ship_fulfillment or deliver_fulfillment
    accepts: a pending fulfillment ships once its order is paid and not canceled,
    a shipped one is delivered.

    Args:
        fulfillment: Fulfillment with its order; the order is queried unless loaded.

    Returns:
        SHIPPED or DELIVERED, or None when the fulfillment cannot move on.
    """
    if fulfillment.status == Fulfillment.Status.SHIPPED:
        return Fulfillment.Status.DELIVERED
    if fulfillment.status != Fulfillment.Status.PENDING:
        return None
    order = fulfillment.order
    if (
        order.status == Order.Status.CANCELED
        or order.payment_status != Order.PaymentStatus.PAID
    ):
        return None
    return Fulfillment.Status.SHIPPED


def _parcels(
    *,
    lines: list[OrderLine],
    fulfillments: list[Fulfillment],
    items: Mapping[int, list[FulfillmentLine]],
) -> list[Parcel]:
    """Pair each fulfillment with the loaded order lines it carries."""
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
    """Return where the order stands, judged by its status and its parcels."""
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
