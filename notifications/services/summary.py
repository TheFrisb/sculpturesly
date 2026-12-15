from datetime import date, datetime, time, timedelta

from django.db.models import Min, Q, Sum
from django.utils import timezone

from accounts.models import User
from common.money import ZERO, format_money
from mailer.models import OutboundEmail
from newsletter.models import Subscriber
from notifications.discord import BLUE, GREEN, GREY, ORANGE, link
from notifications.services.base import (
    admin_url,
    format_age,
    format_growth,
    list_url,
    order_url,
    send_embed,
    when_on,
)
from notifications.services.orders import get_costs
from orders.models import Order, OrderEvent
from payments.models import Payment, WebhookEvent
from reviews.models import MAX_RATING, Review

WAITING_STATUSES = (Order.Status.UNFULFILLED, Order.Status.PARTIALLY_FULFILLED)
WAITING_PAYMENT_STATUSES = (
    Order.PaymentStatus.PAID,
    Order.PaymentStatus.PARTIALLY_REFUNDED,
)
FAILED_EMAIL_DAYS = 7
WEBHOOK_GRACE = timedelta(hours=1)


@when_on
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
    send_embed(
        title="New contact message",
        color=BLUE,
        description="Read it in the store's inbox.",
        fields={
            "Subject": subject,
            "Order": link(label=str(order), url=order_url(order.pk)) if order else "",
        },
    )


@when_on
def notify_review_submitted(*, review: Review) -> None:
    """Tell the Discord channel that a buyer wrote a review that awaits moderation.

    A low rating is coloured orange, so an unhappy buyer is noticed.

    Args:
        review: The new review; the headline links to it in the admin.
    """
    send_embed(
        title=f"New {review.rating}/{MAX_RATING} review to moderate",
        color=ORANGE if review.rating <= 2 else BLUE,
        fields={"Product": review.product.name},
        url=admin_url("admin:reviews_review_change", review.pk),
    )


@when_on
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
    cost = get_costs(order_ids=paid)
    confirmed = Subscriber.objects.exclude(confirmed_at=None)
    customers = User.objects.filter(is_staff=False, email_verified_at__isnull=False)
    waiting = _waiting()
    send_embed(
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
            "Newsletter": format_growth(
                new=confirmed.filter(
                    confirmed_at__gte=start, confirmed_at__lt=during["created_at__lt"]
                ).count(),
                total=confirmed.count(),
            ),
            "Accounts": format_growth(
                new=customers.filter(**during).count(), total=customers.count()
            ),
        },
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
            + (f", the oldest paid {format_age(oldest)}" if oldest else ""),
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
            url=list_url(name, query),
        )
        for count, text, name, query in counts
        if count
    ]
