from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import wraps
from typing import Any

from django.conf import settings
from django.db.models import Count, DecimalField, F, Min, Q, Sum
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from common.money import ZERO, format_money
from common.tasks import enqueue_on_commit
from mailer.models import OutboundEmail
from newsletter.models import Subscriber
from notifications import tasks
from notifications.discord import BLUE, GREEN, GREY, ORANGE, RED, build_embed, link
from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine
from payments.models import Payment, WebhookEvent
from reviews.models import MAX_RATING, Review
from suppliers.models import (
    StockMovement,
    SupplierFeed,
    SupplierFeedRun,
    SupplierItem,
    SupplierStock,
)

PAYMENT_TITLES = {
    Payment.Status.PARTIALLY_PAID: "Payment of the wrong amount",
    Payment.Status.FAILED: "Payment failed",
    Payment.Status.PAID: "Paid after the order was canceled, refund it in Stripe",
    Payment.Status.REFUNDED: "Payment refunded",
    Payment.Status.PARTIALLY_REFUNDED: "Payment partly refunded",
}
REFUNDED_STATUSES = (Payment.Status.REFUNDED, Payment.Status.PARTIALLY_REFUNDED)
PAID_ORDER_STATUSES = (
    Order.PaymentStatus.PAID,
    Order.PaymentStatus.PARTIALLY_REFUNDED,
    Order.PaymentStatus.REFUNDED,
)
WAITING_STATUSES = (Order.Status.UNFULFILLED, Order.Status.PARTIALLY_FULFILLED)
WAITING_PAYMENT_STATUSES = (
    Order.PaymentStatus.PAID,
    Order.PaymentStatus.PARTIALLY_REFUNDED,
)
SHIPPED_STATUSES = (Fulfillment.Status.SHIPPED, Fulfillment.Status.DELIVERED)
ORDER_EMAILS = "orders/emails/"
LISTED_ORDERS = 15
LISTED_STOCKS = 10
FAILED_EMAIL_DAYS = 7
WEBHOOK_GRACE = timedelta(hours=1)
EMAIL_FAILURE_QUIET = timedelta(hours=1)


def _when_on(notify: Callable[..., None]) -> Callable[..., None]:
    """Make a notify_* function do nothing, queries included, while the URL is unset."""

    @wraps(notify)
    def wrapped(**kwargs: Any) -> None:
        if settings.DISCORD_WEBHOOK_URL:
            notify(**kwargs)

    return wrapped


STRIPE_PAYMENT_URL = "https://dashboard.stripe.com/{mode}payments/{reference}"


@_when_on
def notify_order_paid(*, order: Order) -> None:
    """Queue post_order_paid for the order once the current transaction commits.

    Nothing is read or built here, so a message that cannot be made never
    undoes the payment that called this.

    Args:
        order: A paid order.
    """
    enqueue_on_commit(tasks.post_order_paid_task, order_id=order.pk)


@_when_on
def notify_payment_problem(*, payment: Payment) -> None:
    """Queue post_payment_problem for the payment once the transaction commits.

    Args:
        payment: Payment that is partially paid, failed, refunded, partly
            refunded, or paid while its order is canceled.
    """
    enqueue_on_commit(
        tasks.post_payment_problem_task, payment_id=payment.pk, status=payment.status
    )


@_when_on
def notify_payment_disputed(*, payment: Payment, status: str, reason: str) -> None:
    """Queue post_payment_disputed for the payment once the transaction commits.

    Args:
        payment: The disputed payment.
        status: The dispute's status at the provider, such as needs_response,
            won or lost.
        reason: The reason the bank gave, if any.
    """
    enqueue_on_commit(
        tasks.post_payment_disputed_task,
        payment_id=payment.pk,
        status=status,
        reason=reason,
    )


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
    cost = _costs(order_ids=[order.pk])
    _notify(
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
        url=_order_url(order.pk),
    )


def post_payment_problem(*, payment: Payment, status: str) -> None:
    """Tell the Discord channel about a payment that needs a person's attention.

    The headline follows status: partially paid, failed, refunded, partly
    refunded, or paid while its order is canceled. It links to the payment in the
    admin, and the message links to the order and to the payment in Stripe's
    dashboard. A refund also says where the order stands now and how many of its
    parcels had left.

    Args:
        payment: The payment, with its amounts as they are now.
        status: The payment's status as the problem arose.
    """
    is_refund = status in REFUNDED_STATUSES
    _notify(
        title=f"{PAYMENT_TITLES[Payment.Status(status)]}: order {payment.order}",
        color=GREY if is_refund else ORANGE,
        fields={
            "Expected": format_money(payment.amount),
            "Received": format_money(payment.paid_amount),
            "Refunded": format_money(payment.refunded_amount)
            if payment.refunded_amount
            else "",
            "Order now": _standing(order_id=payment.order_id) if is_refund else "",
            "Parcels shipped": _shipped(order_id=payment.order_id) if is_refund else "",
            "Order": link(
                label=str(payment.order),
                url=_order_url(payment.order.pk),
            ),
            "Stripe": link(label="Open payment", url=_stripe_url(payment=payment)),
        },
        url=_admin_url("admin:payments_payment_change", payment.pk),
    )


def post_payment_disputed(*, payment: Payment, status: str, reason: str) -> None:
    """Tell the Discord channel that a customer disputed a payment with their bank.

    A dispute that is open or lost is red, one that was won is grey. The message
    links to the order in the admin and to the payment in Stripe's dashboard,
    where the dispute is answered.

    Args:
        payment: The disputed payment, with its order.
        status: The dispute's status at the provider, such as needs_response,
            won or lost.
        reason: The reason the bank gave, if any.
    """
    _notify(
        title=f"Payment disputed ({status}): order {payment.order}",
        color=GREY if status == "won" else RED,
        fields={
            "Paid": format_money(payment.paid_amount),
            "Reason": reason,
            "Parcels shipped": _shipped(order_id=payment.order_id),
            "Order": link(
                label=str(payment.order),
                url=_order_url(payment.order.pk),
            ),
            "Stripe": link(label="Open payment", url=_stripe_url(payment=payment)),
        },
        url=_admin_url("admin:payments_payment_change", payment.pk),
    )


@_when_on
def notify_orders_canceled(*, orders: Sequence[Order]) -> None:
    """Tell the Discord channel which unpaid orders the sweep canceled.

    The first LISTED_ORDERS are listed, each linked to its page in the admin with
    its total, above what they were worth together.

    Args:
        orders: Orders canceled in one sweep.
    """
    count = len(orders)
    listed = [
        f"{link(label=f'Order {order}', url=_order_url(order.pk))}"
        f" · {format_money(order.total)}"
        for order in orders[:LISTED_ORDERS]
    ]
    if count > LISTED_ORDERS:
        listed.append(f"and {count - LISTED_ORDERS} more")
    _notify(
        title=f"{count} unpaid order{'s' if count != 1 else ''} canceled",
        color=GREY,
        description="\n".join(["Not paid in time; the stock is released.", *listed]),
        fields={"Worth": format_money(sum((order.total for order in orders), ZERO))},
        url=settings.SITE_URL
        + reverse("admin:orders_order_changelist")
        + f"?status__exact={Order.Status.CANCELED}",
    )


@_when_on
def notify_contact_message(*, subject: str, order_number: str = "") -> None:
    """Tell the Discord channel that a contact message reached the store's inbox.

    Neither the sender nor the text is included.

    Args:
        subject: Label of the subject the sender picked.
        order_number: Order number the sender typed; shown, linked to the order in
            the admin, only when an order has that number.
    """
    number = order_number.strip().lstrip("#")
    order = (
        Order.objects.filter(pk=number).first()
        if number.isascii() and number.isdigit()
        else None
    )
    _notify(
        title="New contact message",
        color=BLUE,
        description="Read it in the store's inbox.",
        fields={
            "Subject": subject,
            "Order": link(label=str(order), url=_order_url(order.pk)) if order else "",
        },
    )


@_when_on
def notify_review_submitted(*, review: Review) -> None:
    """Tell the Discord channel that a buyer wrote a review that awaits moderation.

    A low rating is coloured orange, so an unhappy buyer is noticed.

    Args:
        review: The new review; the headline links to it in the admin.
    """
    _notify(
        title=f"New {review.rating}/{MAX_RATING} review to moderate",
        color=ORANGE if review.rating <= 2 else BLUE,
        fields={"Product": review.product.name},
        url=_admin_url("admin:reviews_review_change", review.pk),
    )


@_when_on
def notify_feed_run(*, run: SupplierFeedRun) -> None:
    """Tell the Discord channel how a supplier feed import ended.

    Next to the run's counts it says how long the run took, how many stocks it
    left with none to sell and how many it brought back, and how many of the
    feed's items wait for a decision. A run that succeeded turns orange when
    orders hold more of a piece than the supplier still has, and lists the first
    LISTED_STOCKS of those pieces.

    Args:
        run: A finished run, succeeded or failed.
    """
    failed = run.status == SupplierFeedRun.Status.FAILED
    short = [] if failed else _short_stocks(feed=run.feed)
    moved = StockMovement.objects.filter(
        stock__feed=run.feed,
        created_at__gte=run.created_at,
        reference=f"feed_run:{run.pk}",
        reason=StockMovement.Reason.IMPORT,
    ).aggregate(
        emptied=Count(
            "pk", filter=Q(quantity_delta__lt=0, stock__quantity_available__lte=0)
        ),
        refilled=Count(
            "pk",
            filter=Q(
                quantity_delta__gt=0,
                stock__quantity__lte=F("quantity_delta")
                + F("stock__quantity_allocated"),
            ),
        ),
    )
    undecided = SupplierItem.objects.filter(
        feed=run.feed, status=SupplierItem.Status.UNDECIDED
    ).count()
    _notify(
        title=f"Feed import {run.status}: {run.feed}",
        color=RED if failed else ORANGE if short else GREEN,
        description=run.error
        or "\n".join(
            ["Orders hold more than the supplier has:", *short] if short else []
        ),
        fields={
            "Created": run.created_count,
            "Updated": run.updated_count,
            "Unchanged": run.unchanged_count,
            "Deactivated": run.deactivated_count,
            "Invalid": run.invalid_count,
            "Skipped": run.skipped_count,
            "Price warnings": len(run.price_warnings),
            "Sold out": moved["emptied"] or "",
            "Back in stock": moved["refilled"] or "",
            "To review": link(
                label=str(undecided),
                url=_list_url(
                    "admin:suppliers_supplieritem_changelist",
                    f"status__exact={SupplierItem.Status.UNDECIDED}",
                ),
            )
            if undecided
            else "",
            "Took": f"{(run.finished_at - run.created_at).total_seconds():.0f} s"
            if run.finished_at
            else "",
            "File": run.source,
        },
        url=_admin_url("admin:suppliers_supplierfeedrun_change", run.pk),
    )


@_when_on
def notify_feed_stale(*, feed: SupplierFeed, imported_at: datetime | None) -> None:
    """Tell the Discord channel that a feed's stock and prices have grown old.

    The headline says how many days passed since the feed's last successful
    import and links to the feed in the admin; the message says how many stocks
    for sale hang on it.

    Args:
        feed: A feed with stock for sale.
        imported_at: When its last successful import ended; None when it never
            had one.
    """
    days = (timezone.now() - imported_at).days if imported_at else None
    _notify(
        title=f"Feed {feed}: never imported"
        if days is None
        else f"Feed {feed}: {days} days since the last import",
        color=ORANGE,
        description="The shop sells from the stock and prices of that import. "
        "Import the supplier's current file and push it.",
        fields={
            "Last import": f"{imported_at:%A} {imported_at.day} {imported_at:%B}"
            if imported_at
            else "",
            "Stocks for sale": SupplierStock.objects.filter(
                feed=feed, is_active=True
            ).count(),
        },
        url=_admin_url("admin:suppliers_supplierfeed_change", feed.pk),
    )


@_when_on
def notify_email_undelivered(*, email: OutboundEmail) -> None:
    """Tell the Discord channel that an email bounced or was reported as spam.

    The message names the kind of email and the provider's reason, never the
    recipient. An order's email also links to the order, whose customer did not
    get it.

    Args:
        email: A bounced or complained-about email; the headline links to it in
            the admin.
    """
    is_complaint = email.status == OutboundEmail.Status.COMPLAINED
    _notify(
        title="Email reported as spam" if is_complaint else "Email bounced",
        color=RED if is_complaint else ORANGE,
        fields={
            "Email": email.template.rpartition("/")[2],
            "Reason": email.error,
            "Order": _email_order(email=email),
        },
        url=_admin_url("admin:mailer_outboundemail_change", email.pk),
    )


@_when_on
def notify_email_failed(*, email: OutboundEmail) -> None:
    """Tell the Discord channel that an email will not be sent without a person.

    The message names the kind of email and how often it was tried, never the
    recipient or the provider's words, which can hold the address. An order's
    email also links to the order. One kind of email is told once per
    EMAIL_FAILURE_QUIET: when the provider refuses every email, the others are
    in the admin's list of failed emails, which the message links to, and in the
    daily summary's count.

    Args:
        email: An email that failed with no retry left; the headline links to it
            in the admin, where its reason is and "Send again" sends it.
    """
    told = OutboundEmail.objects.filter(
        status=OutboundEmail.Status.FAILED,
        retry_at=None,
        template=email.template,
        last_updated_at__gte=timezone.now() - EMAIL_FAILURE_QUIET,
    ).exclude(pk=email.pk)
    if told.exists():
        return
    _notify(
        title=f"Email not sent: {email.template.rpartition('/')[2]}",
        color=RED,
        description="Its page in the admin has the reason. Once that is fixed, "
        'send it with "Send again". Others of its kind that fail within the hour '
        "are not told one by one.",
        fields={
            "Attempts": email.attempts,
            "Order": _email_order(email=email),
            "All failed": link(
                label="Open the list",
                url=_list_url(
                    "admin:mailer_outboundemail_changelist",
                    f"status__exact={OutboundEmail.Status.FAILED}",
                ),
            ),
        },
        url=_admin_url("admin:mailer_outboundemail_change", email.pk),
    )


@_when_on
def notify_webhook_failed(*, event: WebhookEvent, kind: str) -> None:
    """Tell the Discord channel that a payment webhook could not be applied.

    Sent the first time an event fails. The sweep tries it again for an hour,
    which gets it past a failure that passes; one still failing then waits for
    the admin's "Process again" action.

    Args:
        event: The stored event; the headline links to it in the admin.
        kind: Class name of the error that stopped it.
    """
    _notify(
        title=f"Webhook not applied: {event.event_type}",
        color=RED,
        description="It is tried again for an hour. If its page in the admin still "
        'shows an error after that, start it with "Process again".',
        fields={"Error": kind},
        url=_admin_url("admin:payments_webhookevent_change", event.pk),
    )


@_when_on
def notify_daily_summary(*, day: date) -> None:
    """Tell the Discord channel how a day went and what waits for a person now.

    The day's figures are the orders paid, what they brought and what is left of
    that after the supplier's prices, the checkouts canceled unpaid, and the
    newsletter sign-ups confirmed and accounts opened, each with its total so
    far. Above them stands what waits: paid orders not yet shipped, emails that
    failed in the last FAILED_EMAIL_DAYS, webhooks not applied, payments to
    refund and reviews to moderate. The message is orange when anything waits.
    It is sent on a day with nothing to tell too, which shows the task worker
    is running.

    Args:
        day: The day to report, in the store's time zone.
    """
    start = timezone.make_aware(datetime.combine(day, time.min))
    during = {"created_at__gte": start, "created_at__lt": start + timedelta(days=1)}
    events = OrderEvent.objects.filter(**during)
    paid = list(
        events.filter(kind=OrderEvent.Kind.PAID).values_list("order_id", flat=True)
    )
    revenue = Order.objects.filter(pk__in=paid).aggregate(sum=Sum("total"))["sum"]
    revenue = revenue or ZERO
    cost = _costs(order_ids=paid)
    confirmed = Subscriber.objects.exclude(confirmed_at=None)
    customers = User.objects.filter(is_staff=False, email_verified_at__isnull=False)
    waiting = _waiting()
    _notify(
        title=f"{day:%A} {day.day} {day:%B}",
        color=ORANGE if waiting else GREEN if paid else GREY,
        description="\n".join(
            ["**Waits for you**", *(f"• {line}" for line in waiting)]
            if waiting
            else ["Nothing waits for you."]
        ),
        fields={
            "Orders paid": len(paid),
            "Revenue": format_money(revenue),
            "Margin before VAT": ""
            if cost is None or not paid
            else format_money(revenue - cost),
            "Left unpaid": events.filter(
                kind=OrderEvent.Kind.CANCELED,
                order__payment_status=Order.PaymentStatus.UNPAID,
            ).count(),
            "Newsletter": _growth(
                new=confirmed.filter(
                    confirmed_at__gte=start, confirmed_at__lt=during["created_at__lt"]
                ).count(),
                total=confirmed.count(),
            ),
            "Accounts": _growth(
                new=customers.filter(**during).count(), total=customers.count()
            ),
        },
    )


def _notify(**embed: Any) -> None:
    """Queue one embed for the channel on commit."""
    enqueue_on_commit(
        tasks.send_discord_message_task, payload={"embeds": [build_embed(**embed)]}
    )


def _waiting() -> list[str]:
    """Return one line, linked to its list in the admin, per kind of work that waits."""
    now = timezone.now()
    orders = Order.objects.filter(
        status__in=WAITING_STATUSES, payment_status__in=WAITING_PAYMENT_STATUSES
    )
    oldest = OrderEvent.objects.filter(
        order__in=orders, kind=OrderEvent.Kind.PAID
    ).aggregate(first=Min("created_at"))["first"]
    unshipped = (
        f"status__in={','.join(WAITING_STATUSES)}"
        f"&payment_status__in={','.join(WAITING_PAYMENT_STATUSES)}"
    )
    counts = [
        (
            orders.count(),
            "paid order{s} to ship"
            + (f", the oldest paid {_age(oldest)}" if oldest else ""),
            "admin:orders_order_changelist",
            unshipped,
        ),
        (
            OutboundEmail.objects.filter(
                status=OutboundEmail.Status.FAILED,
                retry_at=None,
                created_at__gte=now - timedelta(days=FAILED_EMAIL_DAYS),
            ).count(),
            f"email{{s}} not sent in the last {FAILED_EMAIL_DAYS} days",
            "admin:mailer_outboundemail_changelist",
            f"status__exact={OutboundEmail.Status.FAILED}",
        ),
        (
            WebhookEvent.objects.filter(
                processed_at=None, received_at__lt=now - WEBHOOK_GRACE
            )
            .exclude(payload={})
            .count(),
            "payment webhook{s} not applied",
            "admin:payments_webhookevent_changelist",
            "processed_at__isempty=1",
        ),
        (
            Payment.objects.filter(
                Q(status=Payment.Status.PAID, order__status=Order.Status.CANCELED)
                | Q(status=Payment.Status.PARTIALLY_PAID)
            ).count(),
            "payment{s} to refund in Stripe",
            "admin:payments_payment_changelist",
            "needs_refund=yes",
        ),
        (
            Review.objects.filter(status=Review.Status.PENDING).count(),
            "review{s} to moderate",
            "admin:reviews_review_changelist",
            f"status__exact={Review.Status.PENDING}",
        ),
    ]
    return [
        link(
            label=f"{count} {text.format(s='' if count == 1 else 's')}",
            url=_list_url(name, query),
        )
        for count, text, name, query in counts
        if count
    ]


def _short_stocks(*, feed: SupplierFeed) -> list[str]:
    """Return a line per stock of the feed that orders hold more of than it has."""
    stocks = (
        SupplierStock.objects.filter(feed=feed, quantity_allocated__gt=0)
        .filter(Q(is_active=False) | Q(feed_quantity__lt=F("quantity_allocated")))
        .select_related("variant")
        .order_by("pk")
    )
    lines = [
        f"{stock.variant.sku}: orders hold {stock.quantity_allocated}, "
        + (
            f"the feed has {stock.feed_quantity}"
            if stock.is_active
            else "the feed no longer lists it"
        )
        for stock in stocks[:LISTED_STOCKS]
    ]
    more = stocks.count() - len(lines)
    return [*lines, f"and {more} more"] if more > 0 else lines


def _costs(*, order_ids: Iterable[int]) -> Decimal | None:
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
        email__iexact=order.email, payment_status__in=PAID_ORDER_STATUSES
    ).count()
    return f"{kind}, order no. {count}" if count > 1 else f"{kind}, first order"


def _standing(*, order_id: int) -> str:
    """Return the order's status and payment status as they are stored now."""
    order = Order.objects.get(pk=order_id)
    return f"{order.get_status_display()}, {order.get_payment_status_display()}"


def _shipped(*, order_id: int) -> str:
    """Return how many of the order's parcels have left, such as "1 of 2"."""
    parcels = Fulfillment.objects.filter(order_id=order_id)
    shipped = parcels.filter(status__in=SHIPPED_STATUSES).count()
    return f"{shipped} of {parcels.count()}"


def _email_order(*, email: OutboundEmail) -> str:
    """Return a link to the order an order email was about, or "".

    The email log does not keep the order, so it is the latest order of the
    recipient's address.
    """
    if not email.template.startswith(ORDER_EMAILS):
        return ""
    order = Order.objects.filter(email__iexact=email.to).order_by("-pk").first()
    return link(label=f"Order {order}", url=_order_url(order.pk)) if order else ""


def _growth(*, new: int, total: int) -> str:
    """Return a day's new rows beside the total, such as "+3, 214 in all"."""
    return f"+{new}, {total} in all"


def _age(moment: datetime) -> str:
    """Return how long ago moment was, in whole days, such as "4 days ago"."""
    days = (timezone.now() - moment).days
    return "today" if days < 1 else f"{days} day{'' if days == 1 else 's'} ago"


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


def _stripe_url(*, payment: Payment) -> str:
    """Return the payment's page in Stripe's dashboard, or "" when it has none."""
    reference = payment.provider_data.get("payment_intent")
    if payment.provider != "stripe" or not reference:
        return ""
    mode = "test/" if settings.STRIPE_SECRET_KEY.startswith("sk_test") else ""
    return STRIPE_PAYMENT_URL.format(mode=mode, reference=reference)


def _admin_url(name: str, pk: int) -> str:
    """Return the absolute address of an object's admin change page."""
    return settings.SITE_URL + reverse(name, args=[pk])


def _order_url(pk: int) -> str:
    """Return the absolute address of an order's page in the admin."""
    return _admin_url("admin:orders_order_change", pk)


def _list_url(name: str, query: str) -> str:
    """Return the absolute address of an admin list, filtered by query."""
    return f"{settings.SITE_URL}{reverse(name)}?{query}"
