import logging
from contextlib import suppress

from django.db import transaction
from django.utils import timezone

from accounts.models import User
from common.tasks import enqueue_on_commit
from notifications.services import notify_payment_problem
from orders.exceptions import OrderCanceledError
from orders.models import Order, OrderLine
from orders.services import mark_order_paid
from payments import tasks
from payments.exceptions import PaymentUnavailableError
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent
from payments.providers import get_payment_provider
from payments.providers.base import (
    CheckoutContents,
    CheckoutDiscount,
    CheckoutItem,
    CheckoutState,
    PaymentProviderError,
    WebhookNotice,
)

logger = logging.getLogger(__name__)

DELIVERY_ITEM = "Delivery"
OPEN_STATUSES = (Payment.Status.PENDING, Payment.Status.PROCESSING)
ADVANCES = {
    Payment.Status.PROCESSING: {Payment.Status.PENDING},
    Payment.Status.EXPIRED: set(OPEN_STATUSES),
    Payment.Status.FAILED: set(OPEN_STATUSES),
    Payment.Status.PAID: {
        *OPEN_STATUSES,
        Payment.Status.EXPIRED,
        Payment.Status.FAILED,
        Payment.Status.CANCELED,
    },
}


def start_payment(*, order: Order, success_url: str, cancel_url: str) -> Payment:
    """Open the provider's payment page for an unpaid order.

    Args:
        order: Order to pay.
        success_url: Where the provider sends the customer after paying.
        cancel_url: Where it sends a customer who backs out.

    Returns:
        The pending payment holding the page's address, reference and expiry.

    Raises:
        PaymentUnavailableError: when the provider fails; the payment is kept as
            failed and the order stays unpaid.
    """
    provider = get_payment_provider()
    with transaction.atomic():
        payment = Payment.objects.create(
            order=order,
            provider=provider.name,
            currency=order.currency,
            amount=order.total,
        )
        PaymentEvent.objects.create(
            payment=payment, kind=PaymentEvent.Kind.CREATED, amount=payment.amount
        )
    try:
        customer = _ensure_customer(order=order)
        session = provider.start_checkout(
            payment=payment,
            customer=customer,
            contents=_checkout_contents(order=order),
            success_url=success_url,
            cancel_url=cancel_url,
        )
    except PaymentProviderError as exc:
        logger.exception("Could not start payment %s", payment.token)
        _apply_state(payment=payment, state=CheckoutState(status=Payment.Status.FAILED))
        raise PaymentUnavailableError() from exc
    payment.provider_reference = session.reference
    payment.checkout_url = session.url
    payment.expires_at = session.expires_at
    payment.provider_data = {"customer": customer.provider_reference}
    payment.save(
        update_fields=[
            "provider_reference",
            "checkout_url",
            "expires_at",
            "provider_data",
            "last_updated_at",
        ]
    )
    logger.info(
        "Payment %s started for order %s: %s %s",
        payment.token,
        order.pk,
        payment.amount,
        payment.currency,
    )
    return payment


def sync_payment(*, payment: Payment) -> Payment:
    """Ask the provider where an open payment stands and record the answer.

    Args:
        payment: Payment to check.

    Returns:
        The payment in its current state; a paid one has marked its order paid.

    Raises:
        PaymentUnavailableError: when the provider cannot be reached.
    """
    if payment.status not in OPEN_STATUSES:
        return payment
    if not payment.provider_reference:
        return _apply_state(
            payment=payment, state=CheckoutState(status=Payment.Status.FAILED)
        )
    try:
        state = get_payment_provider().get_checkout(payment=payment)
    except PaymentProviderError as exc:
        logger.warning("Could not check payment %s: %s", payment.token, exc)
        raise PaymentUnavailableError() from exc
    return _apply_state(payment=payment, state=state)


def cancel_payment(*, payment: Payment) -> Payment:
    """Close an open payment's page so it can no longer be paid.

    Args:
        payment: Payment whose page to close.

    Returns:
        The payment in its current state; check it is not paid or processing
        before giving the order up.

    Raises:
        PaymentUnavailableError: when the provider cannot be reached.
    """
    if payment.status not in OPEN_STATUSES:
        return payment
    if not payment.provider_reference:
        return _apply_state(
            payment=payment, state=CheckoutState(status=Payment.Status.FAILED)
        )
    try:
        state = get_payment_provider().expire_checkout(payment=payment)
    except PaymentProviderError as exc:
        logger.warning("Could not close payment %s: %s", payment.token, exc)
        raise PaymentUnavailableError() from exc
    return _apply_state(payment=payment, state=state)


def refund_payment(*, payment: Payment) -> Payment:
    """Give a paid payment's full amount back to the customer.

    Args:
        payment: Paid payment to refund.

    Returns:
        The locked, re-fetched payment, refunded.

    Raises:
        PaymentUnavailableError: when the provider cannot be reached.
    """
    if payment.status != Payment.Status.PAID:
        return payment
    try:
        reference = get_payment_provider().refund(payment=payment)
    except PaymentProviderError as exc:
        logger.warning("Could not refund payment %s: %s", payment.token, exc)
        raise PaymentUnavailableError() from exc
    with transaction.atomic():
        payment = _lock_payment(payment_id=payment.pk)
        if payment.status != Payment.Status.PAID:
            return payment
        payment.status = Payment.Status.REFUNDED
        payment.refunded_amount = payment.paid_amount
        payment.save(update_fields=["status", "refunded_amount", "last_updated_at"])
        PaymentEvent.objects.create(
            payment=payment,
            kind=PaymentEvent.Kind.REFUNDED,
            amount=payment.refunded_amount,
            provider_reference=reference,
        )
        notify_payment_problem(payment=payment)
        logger.info(
            "Payment %s of order %s refunded: %s %s",
            payment.token,
            payment.order_id,
            payment.refunded_amount,
            payment.currency,
        )
    return payment


def record_webhook(*, notice: WebhookNotice) -> WebhookEvent:
    """Store a verified webhook and queue its processing.

    Args:
        notice: Event read by the provider's parse_webhook.
    """
    event, created = WebhookEvent.objects.get_or_create(
        provider=get_payment_provider().name,
        event_id=notice.event_id,
        defaults={"event_type": notice.event_type, "payload": notice.payload},
    )
    logger.info(
        "Webhook %s (%s) %s",
        notice.event_id,
        notice.event_type,
        "received" if created else "received again",
    )
    if event.processed_at is None:
        enqueue_on_commit(tasks.process_webhook_event_task, webhook_event_id=event.pk)
    return event


def process_webhook_event(*, event: WebhookEvent) -> WebhookEvent:
    """Apply the payment state a stored webhook carries.

    Args:
        event: Stored event; re-fetched and row-locked inside the call.

    Returns:
        The event, stamped as processed. When applying it fails, the error is
        stored on the event and raised.
    """
    try:
        with transaction.atomic():
            event = WebhookEvent.objects.select_for_update().get(pk=event.pk)
            if event.processed_at is not None:
                return event
            update = get_payment_provider().checkout_update(payload=event.payload)
            payment = (
                Payment.objects.filter(
                    provider=event.provider, provider_reference=update.reference
                ).first()
                if update
                else None
            )
            if update and payment:
                _apply_state(payment=payment, state=update.state, webhook=event)
            elif update:
                logger.warning(
                    "Webhook %s (%s) matches no payment: %s",
                    event.event_id,
                    event.event_type,
                    update.reference,
                )
            event.processed_at = timezone.now()
            event.error = ""
            event.save(update_fields=["processed_at", "error"])
    except Exception as exc:
        WebhookEvent.objects.filter(pk=event.pk).update(error=repr(exc))
        raise
    return event


def sync_due_payments() -> int:
    """Re-check payments left open past their expiry and refund stranded money.

    A paid payment on a canceled order is refunded.

    Returns:
        The number of payments checked or refunded; one the provider could not
        answer for is left for the next run.
    """
    overdue = Payment.objects.filter(
        status__in=OPEN_STATUSES, expires_at__lt=timezone.now()
    )
    stranded = Payment.objects.filter(
        status=Payment.Status.PAID, order__status=Order.Status.CANCELED
    )
    handled = 0
    for payments, handle in ((overdue, sync_payment), (stranded, refund_payment)):
        for payment in payments:
            with suppress(PaymentUnavailableError):
                handle(payment=payment)
                handled += 1
    return handled


def _apply_state(
    *, payment: Payment, state: CheckoutState, webhook: WebhookEvent | None = None
) -> Payment:
    """Move a payment to the state its provider reports, once per state.

    A state the payment cannot advance to, such as a repeat or a late event,
    changes nothing. A payment of the full amount marks its order paid, and is
    refunded when that order was canceled meanwhile; any other amount is kept as
    partially paid for a person to settle.
    """
    with transaction.atomic():
        payment = _lock_payment(payment_id=payment.pk)
        if payment.status not in ADVANCES.get(state.status, ()):
            return payment
        previous = payment.status
        payment.status = state.status
        if state.status == Payment.Status.PAID:
            payment.paid_amount = state.amount
            payment.provider_data = {
                **payment.provider_data,
                "payment_intent": state.payment_reference,
            }
            if (state.amount, state.currency) == (payment.amount, payment.currency):
                payment.completed_at = timezone.now()
            else:
                payment.status = Payment.Status.PARTIALLY_PAID
                logger.error(
                    "Payment %s expected %s %s, received %s %s",
                    payment.token,
                    payment.amount,
                    payment.currency,
                    state.amount,
                    state.currency,
                    extra={"discord": False},
                )
        payment.save(
            update_fields=[
                "status",
                "paid_amount",
                "provider_data",
                "completed_at",
                "last_updated_at",
            ]
        )
        PaymentEvent.objects.create(
            payment=payment,
            kind=payment.status,
            amount=state.amount or None,
            provider_reference=state.payment_reference,
            webhook=webhook,
        )
        logger.info(
            "Payment %s of order %s: %s -> %s",
            payment.token,
            payment.order_id,
            previous,
            payment.status,
        )
        if payment.status == Payment.Status.PAID:
            try:
                mark_order_paid(order=payment.order)
            except OrderCanceledError:
                logger.warning(
                    "Payment %s arrived for canceled order %s; refund queued",
                    payment.token,
                    payment.order_id,
                )
                enqueue_on_commit(tasks.refund_payment_task, payment_id=payment.pk)
                notify_payment_problem(payment=payment)
        elif payment.status in (
            Payment.Status.PARTIALLY_PAID,
            Payment.Status.FAILED,
        ):
            notify_payment_problem(payment=payment)
    return payment


def _lock_payment(*, payment_id: int) -> Payment:
    """Return the payment re-fetched with its order, its own row locked until commit."""
    return (
        Payment.objects.select_for_update(of=("self",))
        .select_related("order")
        .get(pk=payment_id)
    )


def _checkout_contents(*, order: Order) -> CheckoutContents:
    """List what the payment page shows: the order's lines, delivery and discount.

    When those do not add up to the order's total, the page shows the whole order
    as one item, so the amount charged is always the total.
    """
    contents = CheckoutContents(
        items=[
            CheckoutItem(
                name=", ".join(filter(None, [line.product_name, line.variant_name])),
                unit_amount=line.unit_price,
                quantity=line.quantity,
            )
            for line in OrderLine.objects.filter(order=order).order_by("pk")
        ],
        delivery=(
            CheckoutItem(
                name=DELIVERY_ITEM, unit_amount=order.shipping_price, quantity=1
            )
            if order.shipping_price
            else None
        ),
        discount=(
            CheckoutDiscount(code=order.discount_code, amount=order.discount_amount)
            if order.discount_amount
            else None
        ),
    )
    if contents.total != order.total:
        return CheckoutContents(
            items=[
                CheckoutItem(name=f"Order {order}", unit_amount=order.total, quantity=1)
            ]
        )
    return contents


def _ensure_customer(*, order: Order) -> Customer:
    """Return the provider customer of the order's buyer, saved at the provider.

    A guest has one customer per email. A signed-in buyer has one for the account:
    the first time they pay, the guest customer of their confirmed email becomes
    theirs, and a changed account email is sent along. Nothing is stored unless
    the provider accepted it.

    Raises:
        PaymentProviderError: when the provider fails.
    """
    provider = get_payment_provider()
    if order.user is None:
        is_changed = False
        customer, _ = Customer.objects.get_or_create(
            provider=provider.name, user=None, email=order.email.strip().lower()
        )
    else:
        customer, is_changed = _user_customer(provider=provider.name, user=order.user)
    if is_changed or not customer.provider_reference:
        customer.provider_reference = provider.save_customer(customer=customer)
        customer.save()
    return customer


def _user_customer(*, provider: str, user: User) -> tuple[Customer, bool]:
    """Return the user's customer, unsaved where it changed, and whether it did."""
    email = user.email.strip().lower()
    customer = Customer.objects.filter(provider=provider, user=user).first()
    if customer is None and user.email_verified_at is not None:
        customer = Customer.objects.filter(
            provider=provider, user=None, email=email
        ).first()
    if customer is None:
        return Customer(provider=provider, user=user, email=email), True
    if customer.user_id == user.pk and customer.email == email:
        return customer, False
    customer.user = user
    customer.email = email
    return customer, True
