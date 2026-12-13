from typing import Any

from django.conf import settings
from django.urls import reverse

from accounts.models import User
from common.money import format_money
from common.tasks import enqueue_on_commit
from mailer.models import OutboundEmail
from newsletter.models import Subscriber
from notifications.discord import BLUE, GREEN, GREY, ORANGE, RED, build_embed, link
from notifications.tasks import send_discord_message_task
from orders.models import Order, OrderLine
from payments.models import Payment
from reviews.models import MAX_RATING, Review
from suppliers.models import SupplierFeedRun

PAYMENT_TITLES = {
    Payment.Status.PARTIALLY_PAID: "Payment of the wrong amount",
    Payment.Status.FAILED: "Payment failed",
    Payment.Status.PAID: "Paid after the order was canceled, refund it in Stripe",
    Payment.Status.REFUNDED: "Payment refunded",
    Payment.Status.PARTIALLY_REFUNDED: "Payment partly refunded",
}
REFUNDED_STATUSES = (Payment.Status.REFUNDED, Payment.Status.PARTIALLY_REFUNDED)
STRIPE_PAYMENT_URL = "https://dashboard.stripe.com/{mode}payments/{reference}"


def notify_order_paid(*, order: Order) -> None:
    """Tell the Discord channel that an order was paid.

    The message carries the pieces, each linked to its page in the shop, the
    amounts, the delivery country, the voucher code and where the visit came
    from, and no name, email or address. Its headline links to the order in the
    admin.

    Args:
        order: A paid order.
    """
    address = order.shipping_address
    _notify(
        title=f"Order {order} paid",
        color=GREEN,
        description="\n".join(
            f"{line.quantity} × {_piece(line=line)} ({line.sku})"
            for line in OrderLine.objects.filter(order=order).select_related(
                "variant__product"
            )
        ),
        fields={
            "Total": format_money(order.total),
            "Delivery": format_money(order.shipping_price),
            "Country": address.country if address else "",
            "Voucher": order.discount_code,
            "Source": _source(order=order),
            "Customer note": "Yes" if order.customer_note else "",
        },
        url=_admin_url("admin:orders_order_change", order.pk),
    )


def notify_payment_problem(*, payment: Payment) -> None:
    """Tell the Discord channel about a payment that needs a person's attention.

    The headline follows the payment's status: partially paid, failed, refunded,
    partly refunded, or paid while its order is canceled. It links to the payment
    in the admin, and the message links to the order and to the payment in
    Stripe's dashboard.

    Args:
        payment: Payment in one of those states.
    """
    _notify(
        title=f"{PAYMENT_TITLES[payment.status]}: order {payment.order}",
        color=GREY if payment.status in REFUNDED_STATUSES else ORANGE,
        fields={
            "Expected": format_money(payment.amount),
            "Received": format_money(payment.paid_amount),
            "Refunded": format_money(payment.refunded_amount)
            if payment.refunded_amount
            else "",
            "Order": link(
                label=str(payment.order),
                url=_admin_url("admin:orders_order_change", payment.order.pk),
            ),
            "Stripe": link(label="Open payment", url=_stripe_url(payment=payment)),
        },
        url=_admin_url("admin:payments_payment_change", payment.pk),
    )


def notify_payment_disputed(*, payment: Payment, status: str, reason: str) -> None:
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
            "Order": link(
                label=str(payment.order),
                url=_admin_url("admin:orders_order_change", payment.order.pk),
            ),
            "Stripe": link(label="Open payment", url=_stripe_url(payment=payment)),
        },
        url=_admin_url("admin:payments_payment_change", payment.pk),
    )


def notify_orders_canceled(*, count: int) -> None:
    """Tell the Discord channel how many unpaid orders the sweep canceled.

    Args:
        count: Number of orders canceled in one sweep.
    """
    _notify(
        title=f"{count} unpaid order{'s' if count != 1 else ''} canceled",
        color=GREY,
        description="Not paid in time; the stock is released.",
        url=settings.SITE_URL
        + reverse("admin:orders_order_changelist")
        + f"?status__exact={Order.Status.CANCELED}",
    )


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
            "Order": link(
                label=str(order), url=_admin_url("admin:orders_order_change", order.pk)
            )
            if order
            else "",
        },
    )


def notify_subscriber_confirmed(*, subscriber: Subscriber) -> None:
    """Tell the Discord channel that someone confirmed a newsletter sign-up.

    Args:
        subscriber: The confirmed subscriber; the headline links to it in the admin.
    """
    _notify(
        title="New newsletter subscriber",
        color=BLUE,
        url=_admin_url("admin:newsletter_subscriber_change", subscriber.pk),
    )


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


def notify_account_registered(*, user: User) -> None:
    """Tell the Discord channel that someone created an account.

    Args:
        user: The new account; the headline links to it in the admin.
    """
    _notify(
        title="New account registered",
        color=BLUE,
        url=_admin_url("admin:accounts_user_change", user.pk),
    )


def notify_feed_run(*, run: SupplierFeedRun) -> None:
    """Tell the Discord channel how a supplier feed import ended.

    Args:
        run: A finished run, succeeded or failed.
    """
    failed = run.status == SupplierFeedRun.Status.FAILED
    _notify(
        title=f"Feed import {run.status}: {run.feed}",
        color=RED if failed else GREEN,
        description=run.error,
        fields={
            "Created": run.created_count,
            "Updated": run.updated_count,
            "Unchanged": run.unchanged_count,
            "Deactivated": run.deactivated_count,
            "Invalid": run.invalid_count,
            "Skipped": run.skipped_count,
            "Price warnings": len(run.price_warnings),
            "File": run.source,
        },
        url=_admin_url("admin:suppliers_supplierfeedrun_change", run.pk),
    )


def notify_email_undelivered(*, email: OutboundEmail) -> None:
    """Tell the Discord channel that an email bounced or was reported as spam.

    The message names the kind of email and the provider's reason, never the
    recipient.

    Args:
        email: A bounced or complained-about email; the headline links to it in
            the admin.
    """
    is_complaint = email.status == OutboundEmail.Status.COMPLAINED
    _notify(
        title="Email reported as spam" if is_complaint else "Email bounced",
        color=RED if is_complaint else ORANGE,
        fields={"Email": email.template.rpartition("/")[2], "Reason": email.error},
        url=_admin_url("admin:mailer_outboundemail_change", email.pk),
    )


def _notify(**embed: Any) -> None:
    """Queue one embed for the channel on commit; nothing while the URL is unset."""
    if not settings.DISCORD_WEBHOOK_URL:
        return
    enqueue_on_commit(
        send_discord_message_task, payload={"embeds": [build_embed(**embed)]}
    )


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
