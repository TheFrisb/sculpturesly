from collections.abc import Iterable, Sequence
from decimal import Decimal

from django.conf import settings
from django.db.models import DecimalField, F, Q, Sum
from django.urls import reverse

from common.emails import normalize_email
from common.money import ZERO, format_money
from common.tasks import enqueue_on_commit
from notifications import tasks
from notifications.discord import GREEN, GREY, link
from notifications.services.base import order_url, send_embed, when_on
from orders.models import Fulfillment, FulfillmentLine, Order, OrderLine
from suppliers.models import SupplierStock

PAID_ORDER_STATUSES = (
    Order.PaymentStatus.PAID,
    Order.PaymentStatus.PARTIALLY_REFUNDED,
    Order.PaymentStatus.REFUNDED,
)
LISTED_ORDERS = 15


@when_on
def notify_order_paid(*, order: Order) -> None:
    """Queue post_order_paid for the order once the current transaction commits.

    Nothing is read or built here, so a message that cannot be made never
    undoes the payment that called this.

    Args:
        order: A paid order.
    """
    enqueue_on_commit(tasks.post_order_paid_task, order_id=order.pk)


def post_order_paid(*, order: Order) -> None:
    """Tell the Discord channel that an order was paid.

    The message carries the pieces, each linked to its page in the shop and
    marked when the order took the last one, the amounts, what the pieces and
    their delivery cost at the supplier and what is left of the total after
    that, the parcels per supplier, the delivery country, the discount, whether
    the customer has an account and which of their orders this is, and where the
    visit came from; no name, email or address. Its headline links to the order
    in the admin.

    Args:
        order: A paid order.
    """
    address = order.shipping_address
    lines = list(
        OrderLine.objects.filter(order=order).select_related("variant__product")
    )
    sold_out = _sold_out(
        variant_ids={
            line.variant_id
            for line in lines
            if line.variant_id and line.is_shipping_required
        }
    )
    cost = get_costs(order_ids=[order.pk])
    send_embed(
        title=f"Order {order} paid",
        color=GREEN,
        description="\n".join(
            f"{line.quantity} × {_piece(line=line)} ({line.sku})"
            + (" · sold out now" if line.variant_id in sold_out else "")
            for line in lines
        ),
        fields={
            "Total": format_money(order.total),
            "Delivery": format_money(order.shipping_price),
            "Discount": _discount(order=order),
            "Cost": "" if cost is None else format_money(cost),
            "Margin before VAT": ""
            if cost is None
            else format_money(order.total - cost),
            "Parcels": _parcels(order=order),
            "Country": address.country if address else "",
            "Customer": _customer(order=order),
            "Source": _source(order=order),
            "Customer note": "Yes" if order.customer_note else "",
        },
        url=order_url(order.pk),
    )


@when_on
def notify_orders_canceled(*, orders: Sequence[Order]) -> None:
    """Tell the Discord channel which unpaid orders the sweep canceled.

    The first LISTED_ORDERS are listed, each linked to its page in the admin with
    its total, above what they were worth together.

    Args:
        orders: Orders canceled in one sweep.
    """
    count = len(orders)
    listed = [
        f"{link(label=f'Order {order}', url=order_url(order.pk))}"
        f" · {format_money(order.total)}"
        for order in orders[:LISTED_ORDERS]
    ]
    if count > LISTED_ORDERS:
        listed.append(f"and {count - LISTED_ORDERS} more")
    send_embed(
        title=f"{count} unpaid order{'s' if count != 1 else ''} canceled",
        color=GREY,
        description="\n".join(["Not paid in time; the stock is released.", *listed]),
        fields={"Worth": format_money(sum((order.total for order in orders), ZERO))},
        url=settings.SITE_URL
        + reverse("admin:orders_order_changelist")
        + f"?status__exact={Order.Status.CANCELED}",
    )


def get_costs(*, order_ids: Iterable[int]) -> Decimal | None:
    """Return what the orders' pieces and delivery cost at the supplier.

    None when a piece's cost was not known as its order was placed.
    """
    pieces = FulfillmentLine.objects.filter(fulfillment__order_id__in=order_ids)
    if pieces.filter(unit_cost_price=None).exists():
        return None
    bought = pieces.aggregate(
        sum=Sum(F("unit_cost_price") * F("quantity"), output_field=DecimalField())
    )["sum"]
    carried = Fulfillment.objects.filter(order_id__in=order_ids).aggregate(
        sum=Sum("shipping_cost_price")
    )["sum"]
    return (bought or ZERO) + (carried or ZERO)


def _sold_out(*, variant_ids: set[int]) -> set[int]:
    """Return those of the variants that have nothing left to sell.

    The rule is that of suppliers.selectors.annotate_sold_out: a tracked variant
    needs unallocated units and an untracked one a stock row, from active stocks
    of active suppliers.
    """
    sellable = SupplierStock.objects.filter(
        Q(quantity_available__gt=0) | Q(variant__track_inventory=False),
        variant_id__in=variant_ids,
        is_active=True,
        supplier__is_active=True,
    )
    return variant_ids - set(sellable.values_list("variant_id", flat=True))


def _discount(*, order: Order) -> str:
    """Return the order's discount with its code, or "" without one."""
    if not order.discount_amount:
        return order.discount_code
    code = f" ({order.discount_code})" if order.discount_code else ""
    return f"{format_money(order.discount_amount)}{code}"


def _parcels(*, order: Order) -> str:
    """Return the order's parcels per supplier, such as "2 from Baakman"."""
    parcels = (
        Fulfillment.objects.filter(order=order)
        .values("supplier__name")
        .annotate(count=Sum("package_count"))
        .order_by("supplier__name")
    )
    return ", ".join(f"{row['count']} from {row['supplier__name']}" for row in parcels)


def _customer(*, order: Order) -> str:
    """Return whether the buyer has an account and which paid order of theirs it is."""
    kind = "Account" if order.user_id else "Guest"
    count = Order.objects.filter(
        email=normalize_email(order.email), payment_status__in=PAID_ORDER_STATUSES
    ).count()
    return f"{kind}, order no. {count}" if count > 1 else f"{kind}, first order"


def _source(*, order: Order) -> str:
    """Return the UTM tags of the order's visit, else its referring site, or ""."""
    visitor = getattr(order, "visitor", None)
    if visitor is None:
        return ""
    tags = [visitor.utm_source, visitor.utm_medium, visitor.utm_campaign]
    return " / ".join(tag for tag in tags if tag) or visitor.referrer


def _piece(*, line: OrderLine) -> str:
    """Return the line's product name, linked to its shop page while it exists."""
    if line.variant is None:
        return line.product_name
    path = reverse("shop:product", args=[line.variant.product.slug])
    return link(label=line.product_name, url=settings.SITE_URL + path)
