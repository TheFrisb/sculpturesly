from django.conf import settings

from common.money import format_money
from common.tasks import enqueue_on_commit
from notifications import tasks
from notifications.discord import GREY, ORANGE, RED, link
from notifications.services.base import admin_url, order_url, send_embed, when_on
from orders.models import Fulfillment, Order
from payments.models import Payment, WebhookEvent

PAYMENT_TITLES = {
    Payment.Status.PARTIALLY_PAID: "Payment of the wrong amount",
    Payment.Status.FAILED: "Payment failed",
    Payment.Status.PAID: "Paid after the order was canceled, refund it in Stripe",
    Payment.Status.REFUNDED: "Payment refunded",
    Payment.Status.PARTIALLY_REFUNDED: "Payment partly refunded",
}
REFUNDED_STATUSES = (Payment.Status.REFUNDED, Payment.Status.PARTIALLY_REFUNDED)
SHIPPED_STATUSES = (Fulfillment.Status.SHIPPED, Fulfillment.Status.DELIVERED)
STRIPE_PAYMENT_URL = "https://dashboard.stripe.com/{mode}payments/{reference}"


@when_on
def notify_payment_problem(*, payment: Payment) -> None:
    """Queue post_payment_problem for the payment once the transaction commits.

    Args:
        payment: Payment that is partially paid, failed, refunded, partly
            refunded, or paid while its order is canceled.
    """
    enqueue_on_commit(
        tasks.post_payment_problem_task, payment_id=payment.pk, status=payment.status
    )


@when_on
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
    send_embed(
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
                url=order_url(payment.order.pk),
            ),
            "Stripe": link(label="Open payment", url=_stripe_url(payment=payment)),
        },
        url=admin_url("admin:payments_payment_change", payment.pk),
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
    """Tell the Discord channel that a payment webhook could not be applied.

    Sent the first time an event fails. The sweep tries it again for an hour,
    which gets it past a failure that passes; one still failing then waits for
    the admin's "Process again" action.

    Args:
        event: The stored event; the headline links to it in the admin.
        kind: Class name of the error that stopped it.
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
    """Return the order's status and payment status as they are stored now."""
    order = Order.objects.get(pk=order_id)
    return f"{order.get_status_display()}, {order.get_payment_status_display()}"


def _shipped(*, order_id: int) -> str:
    """Return how many of the order's parcels have left, such as "1 of 2"."""
    parcels = Fulfillment.objects.filter(order_id=order_id)
    shipped = parcels.filter(status__in=SHIPPED_STATUSES).count()
    return f"{shipped} of {parcels.count()}"


def _stripe_url(*, payment: Payment) -> str:
    """Return the payment's page in Stripe's dashboard, or "" when it has none."""
    reference = payment.provider_data.get("payment_intent")
    if payment.provider != "stripe" or not reference:
        return ""
    mode = "test/" if settings.STRIPE_SECRET_KEY.startswith("sk_test") else ""
    return STRIPE_PAYMENT_URL.format(mode=mode, reference=reference)
