from django.conf import settings

from common.money import format_money
from common.tasks import enqueue_on_commit
from notifications import tasks
from notifications.discord import GREY, ORANGE, RED, link
from notifications.services.base import (
    admin_url,
    list_url,
    order_url,
    send_embed,
    when_on,
)
from orders.models import Fulfillment, Order
from payments.models import Payment, WebhookEvent

PROBLEM_DUPLICATE = "duplicate"
PROBLEM_REFUND_FAILED = "refund_failed"
PAYMENT_TITLES = {
    Payment.Status.PARTIALLY_PAID.value: "Payment of the wrong amount",
    Payment.Status.FAILED.value: "Payment failed",
    Payment.Status.CANCELED.value: "Payment canceled while it was being processed",
    Payment.Status.PAID.value: "Paid after the order was canceled, refund it in Stripe",
    Payment.Status.REFUNDED.value: "Payment refunded",
    Payment.Status.PARTIALLY_REFUNDED.value: "Payment partly refunded",
    PROBLEM_DUPLICATE: "Paid a second time, refund this payment in Stripe",
    PROBLEM_REFUND_FAILED: "Refund failed, the money is back in Stripe",
}
REFUNDED_STATUSES = (Payment.Status.REFUNDED, Payment.Status.PARTIALLY_REFUNDED)
SHIPPED_STATUSES = (Fulfillment.Status.SHIPPED, Fulfillment.Status.DELIVERED)
STRIPE_PAYMENT_URL = "https://dashboard.stripe.com/{mode}payments/{reference}"


@when_on
def notify_payment_problem(*, payment: Payment, problem: str = "") -> None:
    """Queue post_payment_problem for the payment on commit.

    Args:
        payment: Payment that is partially paid, failed, canceled while processing,
            refunded, partially refunded, or paid while its order is canceled.
        problem: PROBLEM_DUPLICATE for a second payment of a paid order, or
            PROBLEM_REFUND_FAILED for a refund that did not reach the customer;
            empty when the payment's status says what happened.
    """
    enqueue_on_commit(
        tasks.post_payment_problem_task,
        payment_id=payment.pk,
        status=problem or payment.status,
    )


@when_on
def notify_payment_disputed(*, payment: Payment, status: str, reason: str) -> None:
    """Queue post_payment_disputed for the payment on commit.

    Args:
        payment: The disputed payment.
        status: The provider's dispute status, such as needs_response, won or lost.
        reason: The bank's reason; may be empty.
    """
    enqueue_on_commit(
        tasks.post_payment_disputed_task,
        payment_id=payment.pk,
        status=status,
        reason=reason,
    )


@when_on
def notify_payment_unmatched(*, event: WebhookEvent, reference: str) -> None:
    """Notify Discord that the provider reports a paid payment the store lacks.

    Args:
        event: The stored webhook that reported it.
        reference: The provider's id of the payment.
    """
    send_embed(
        title="Paid in Stripe, unknown to the store",
        color=RED,
        description="No order was marked paid for it. Find the payment in Stripe, "
        "see which order it belongs to, and refund it or settle the order by hand.",
        fields={"Payment": reference, "Event": event.event_type},
        url=admin_url("admin:payments_webhookevent_change", event.pk),
    )


@when_on
def notify_payment_refusals(*, count: int, minutes: int) -> None:
    """Notify Discord that many payments were refused in a short while.

    Args:
        count: Payments refused by a bank or card within the window.
        minutes: Length of the window.
    """
    send_embed(
        title=f"{count} payments declined in the last {minutes} minutes",
        color=ORANGE,
        description="Many declines in a row can mean someone is testing stolen "
        "cards on the checkout. Look at the payments in Stripe, and at Radar's "
        "rules.",
        url=list_url("admin:payments_payment_changelist", "status__exact=failed"),
    )


def post_payment_problem(*, payment: Payment, status: str) -> None:
    """Notify Discord of a payment that needs attention.

    A refund also includes the order's current status and its shipped parcels.

    Args:
        payment: The payment, with its current amounts.
        status: Status when the problem occurred, or the problem's own name; a key
            of PAYMENT_TITLES.
    """
    is_refund = status in REFUNDED_STATUSES
    send_embed(
        title=f"{PAYMENT_TITLES[status]}: order {payment.order}",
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
                url=order_url(payment.order.pk),
            ),
            "Stripe": link(label="Open payment", url=_stripe_url(payment=payment)),
        },
        url=admin_url("admin:payments_payment_change", payment.pk),
    )


def post_payment_disputed(*, payment: Payment, status: str, reason: str) -> None:
    """Notify Discord that a customer disputed a payment with their bank.

    Args:
        payment: The disputed payment, with its order.
        status: The provider's dispute status, such as needs_response, won or lost.
        reason: The bank's reason; may be empty.
    """
    send_embed(
        title=f"Payment disputed ({status}): order {payment.order}",
        color=GREY if status == "won" else RED,
        fields={
            "Paid": format_money(payment.paid_amount),
            "Reason": reason,
            "Parcels shipped": _shipped(order_id=payment.order_id),
            "Order": link(
                label=str(payment.order),
                url=order_url(payment.order.pk),
            ),
            "Stripe": link(label="Open payment", url=_stripe_url(payment=payment)),
        },
        url=admin_url("admin:payments_payment_change", payment.pk),
    )


@when_on
def notify_webhook_failed(*, event: WebhookEvent, kind: str) -> None:
    """Notify Discord that a payment webhook could not be applied.

    Args:
        event: The stored event.
        kind: Class name of the error.
    """
    send_embed(
        title=f"Webhook not applied: {event.event_type}",
        color=RED,
        description="It is tried again for an hour. If its page in the admin still "
        'shows an error after that, start it with "Process again".',
        fields={"Error": kind},
        url=admin_url("admin:payments_webhookevent_change", event.pk),
    )


def _standing(*, order_id: int) -> str:
    """Return the order's stored status and payment status."""
    order = Order.objects.get(pk=order_id)
    return f"{order.get_status_display()}, {order.get_payment_status_display()}"


def _shipped(*, order_id: int) -> str:
    """Return how many of the order's parcels have shipped, such as "1 of 2"."""
    parcels = Fulfillment.objects.filter(order_id=order_id)
    shipped = parcels.filter(status__in=SHIPPED_STATUSES).count()
    return f"{shipped} of {parcels.count()}"


def _stripe_url(*, payment: Payment) -> str:
    """Return the payment's Stripe dashboard URL, or "" when it has none."""
    reference = payment.provider_data.get("payment_intent")
    if payment.provider != "stripe" or not reference:
        return ""
    mode = "test/" if settings.STRIPE_SECRET_KEY.startswith("sk_test") else ""
    return STRIPE_PAYMENT_URL.format(mode=mode, reference=reference)
