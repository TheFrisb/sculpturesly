from collections.abc import Iterable, Sequence
from decimal import Decimal

from django.db.models import DecimalField, F, Q, Sum
from django.urls import reverse

from common.emails import normalize_email
from common.money import ZERO, format_money
from common.seo import absolute_url
from common.tasks import enqueue_on_commit
from notifications import tasks
from notifications.discord import GREEN, GREY, ORANGE, link
from notifications.services.base import list_url, order_url, send_embed, when_on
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
    """Queue post_order_paid for the order on commit.

    Runs no queries, so a failure to build the message cannot roll back the payment.
    """
    enqueue_on_commit(tasks.post_order_paid_task, order_id=order.pk)


def post_order_paid(*, order: Order) -> None:
    """Notify Discord that an order was paid.

    Includes the products, amounts, supplier cost and margin, parcels, delivery country,
    discount, order count and traffic source. Never includes a name, email, address or
    the text of the customer's note.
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
def notify_withdrawal_received(*, order: Order | None) -> None:
    """Notify Discord that a buyer withdrew from a contract on the returns page.

    Never includes the buyer or what they typed. order is None when the number and the
    email address they gave belong to no order.
    """
    send_embed(
        title="Withdrawal received",
        color=ORANGE,
        description="Read it in the store's inbox and answer with the return address.",
        fields={
            "Order": (
                link(label=str(order), url=order_url(order.pk))
                if order
                else "Not found: see the email"
            )
        },
    )


@when_on
def notify_orders_canceled(*, orders: Sequence[Order]) -> None:
    """Notify Discord of the unpaid orders canceled by a sweep.

    Lists up to LISTED_ORDERS orders and the total value of all of them.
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
        url=list_url(
            "admin:orders_order_changelist",
            f"status__exact={Order.Status.CANCELED}",
        ),
    )


def get_costs(*, order_ids: Iterable[int]) -> Decimal | None:
    """Return the supplier cost of the orders' products and delivery.

    None when the cost price of any product is unknown.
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
    """Return the variants that have nothing left to sell.

    Must match suppliers.selectors.annotate_sold_out: a tracked variant needs
    unallocated units and an untracked one a stock row, from active stocks of active
    suppliers.
    """
    sellable = SupplierStock.objects.filter(
        Q(quantity_available__gt=0) | Q(variant__track_inventory=False),
        variant_id__in=variant_ids,
        is_active=True,
        supplier__is_active=True,
    )
    return variant_ids - set(sellable.values_list("variant_id", flat=True))


def _discount(*, order: Order) -> str:
    """Return the discount amount with its code, or only the code when it is zero."""
    if not order.discount_amount:
        return order.discount_code
    code = f" ({order.discount_code})" if order.discount_code else ""
    return f"{format_money(order.discount_amount)}{code}"


def _parcels(*, order: Order) -> str:
    """Return the parcel count per supplier, such as "2 from Baakman"."""
    parcels = (
        Fulfillment.objects.filter(order=order)
        .values("supplier__name")
        .annotate(count=Sum("package_count"))
        .order_by("supplier__name")
    )
    return ", ".join(f"{row['count']} from {row['supplier__name']}" for row in parcels)


def _customer(*, order: Order) -> str:
    """Return the customer's account type and number of paid orders."""
    kind = "Account" if order.user_id else "Guest"
    count = Order.objects.filter(
        email=normalize_email(order.email), payment_status__in=PAID_ORDER_STATUSES
    ).count()
    return f"{kind}, order no. {count}" if count > 1 else f"{kind}, first order"


def _source(*, order: Order) -> str:
    """Return the visit's UTM tags, else its referring site, or ""."""
    visitor = getattr(order, "visitor", None)
    if visitor is None:
        return ""
    tags = [visitor.utm_source, visitor.utm_medium, visitor.utm_campaign]
    return " / ".join(tag for tag in tags if tag) or visitor.referrer


def _piece(*, line: OrderLine) -> str:
    """Return the product name, linked to its shop page if the variant exists."""
    if line.variant is None:
        return line.product_name
    path = reverse("shop:product", args=[line.variant.product.slug])
    return link(label=line.product_name, url=absolute_url(path))
