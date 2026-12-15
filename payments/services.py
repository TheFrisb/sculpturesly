import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.db.models.fields.json import KT
from django.utils import timezone

from accounts.models import User
from common.emails import normalize_email
from common.money import quantize
from common.tasks import enqueue_on_commit
from mailer.services import send_email
from notifications.services import (
    notify_payment_disputed,
    notify_payment_problem,
    notify_webhook_failed,
)
from orders.exceptions import OrderCanceledError
from orders.models import Order, OrderLine
from orders.services import mark_order_paid, mark_order_refunded, record_order_dispute
from payments import tasks
from payments.exceptions import PaymentUnavailableError, UnmatchedChargeError
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent
from payments.providers import get_payment_provider
from payments.providers.base import (
    ChargeUpdate,
    CheckoutContents,
    CheckoutDiscount,
    CheckoutItem,
    CheckoutState,
    PaymentProviderError,
    WebhookNotice,
)
from payments.selectors import REFUND_STATUSES, PaymentState, get_latest_payment

logger = logging.getLogger(__name__)

DELIVERY_ITEM = "Delivery"
LOST_WEBHOOK_AFTER = timedelta(minutes=5)
LOST_WEBHOOK_WINDOW = timedelta(days=3)
FAILED_WEBHOOK_WINDOW = timedelta(hours=1)
DISPUTE_LOST = "lost"
DISPUTE_WON = "won"
ALERT_LATE = "late"
ALERT_MISMATCH = "mismatch"
ALERT_DISPUTE = "dispute"
OPEN_STATUSES = (Payment.Status.PENDING, Payment.Status.PROCESSING)
REFUNDABLE_STATUSES = {
    Payment.Status.PAID,
    Payment.Status.PARTIALLY_PAID,
    Payment.Status.PARTIALLY_REFUNDED,
}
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
    Payment.Status.REFUNDED: REFUNDABLE_STATUSES,
    Payment.Status.PARTIALLY_REFUNDED: REFUNDABLE_STATUSES,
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
        PaymentUnavailableError: when the page cannot be opened, whether the
            provider fails or anything else does; the payment is kept as failed
            and the order stays unpaid.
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
    except Exception as exc:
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


def close_order_payment(*, order: Order) -> PaymentState | None:
    """Close the payment page of an order its customer came back from.

    Args:
        order: Order whose latest payment to close.

    Returns:
        None when the page is closed for good and nothing was paid on it, so the
        order can be given up. Else what the customer did on it: REFUNDED when
        the money went back, MISMATCH when a sum other than the total came, and
        CONFIRMED or CONFIRMING when the payment went through or is under way.

    Raises:
        PaymentUnavailableError: when the provider cannot be reached, or leaves
            the page open, where the customer could still pay on it; the order
            must be left as it is.
    """
    payment = get_latest_payment(order=order)
    if payment is None:
        return None
    status = cancel_payment(payment=payment).status
    if status == Payment.Status.PENDING:
        logger.warning("Payment %s is still open after closing it", payment.token)
        raise PaymentUnavailableError()
    if status in REFUND_STATUSES:
        return PaymentState.REFUNDED
    if status == Payment.Status.PARTIALLY_PAID:
        return PaymentState.MISMATCH
    if status == Payment.Status.PAID:
        return PaymentState.CONFIRMED
    if status == Payment.Status.PROCESSING:
        return PaymentState.CONFIRMING
    return None


def sync_order_payment(*, order: Order) -> Order:
    """Ask the provider about the latest payment of an order that shows unpaid.

    Args:
        order: Order to check; refreshed in place with what the provider said.

    Returns:
        The same order. One that is paid already, or has no payment, is left
        alone, as is one the provider cannot answer for.
    """
    if order.payment_status != Order.PaymentStatus.UNPAID:
        return order
    payment = get_latest_payment(order=order)
    if payment is None:
        return order
    try:
        sync_payment(payment=payment)
    except PaymentUnavailableError:
        return order
    order.refresh_from_db(fields=["status", "payment_status"])
    return order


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

    Raises:
        UnmatchedChargeError: when a refund or dispute names a payment the store
            does not know, as when its paid event has not been applied yet; the
            event stays unprocessed and is tried again like any failed one.
    """
    try:
        with transaction.atomic():
            event = WebhookEvent.objects.select_for_update().get(pk=event.pk)
            if event.processed_at is not None:
                return event
            provider = get_payment_provider()
            update = provider.checkout_update(payload=event.payload)
            charge = None if update else provider.charge_update(payload=event.payload)
            payment = None
            if update:
                payment = Payment.objects.filter(
                    provider=event.provider, provider_reference=update.reference
                ).first()
            elif charge and charge.payment_reference:
                payment = (
                    Payment.objects.alias(
                        payment_intent=KT("provider_data__payment_intent")
                    )
                    .filter(
                        provider=event.provider,
                        payment_intent=charge.payment_reference,
                    )
                    .first()
                )
            if update and payment:
                _apply_state(payment=payment, state=update.state, webhook=event)
            elif charge and payment:
                _apply_charge(payment=payment, charge=charge, webhook=event)
            elif charge:
                raise UnmatchedChargeError(reference=charge.payment_reference)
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
        events = WebhookEvent.objects.filter(pk=event.pk)
        if events.filter(error="").update(error=repr(exc)):
            notify_webhook_failed(event=event, kind=type(exc).__name__)
        else:
            events.update(error=repr(exc))
        raise
    return event


def sync_due_payments() -> int:
    """Re-check payments left open past their expiry.

    Returns:
        The number of payments checked; one the provider could not answer for is
        left for the next run.
    """
    overdue = Payment.objects.filter(
        status__in=OPEN_STATUSES, expires_at__lt=timezone.now()
    )
    handled = 0
    for payment in overdue:
        try:
            sync_payment(payment=payment)
        except PaymentUnavailableError:
            continue
        except Exception:
            logger.exception("Could not sync payment %s", payment.pk)
            continue
        handled += 1
    return handled


def requeue_lost_webhooks() -> int:
    """Queue again the stored webhooks that were never applied.

    A webhook is stored before its task is queued, and Stripe is answered either
    way, so an event whose task was lost, as when Redis was down, would otherwise
    never apply. One received more than LOST_WEBHOOK_AFTER ago and at most
    LOST_WEBHOOK_WINDOW ago, unprocessed and without an error, is queued again;
    processing twice changes nothing. One whose processing failed is queued again
    while it is at most FAILED_WEBHOOK_WINDOW old, which gets it past a failure
    that passes, such as a database restart; after that it waits for a person,
    who starts it with the admin's "Process again" action.

    Returns:
        The number of events queued.
    """
    now = timezone.now()
    lost = (
        WebhookEvent.objects.filter(
            processed_at=None, received_at__lt=now - LOST_WEBHOOK_AFTER
        )
        .filter(
            Q(error="", received_at__gte=now - LOST_WEBHOOK_WINDOW)
            | Q(received_at__gte=now - FAILED_WEBHOOK_WINDOW)
        )
        .values_list("pk", flat=True)
    )
    queued = 0
    with transaction.atomic():
        for event_id in lost:
            enqueue_on_commit(
                tasks.process_webhook_event_task, webhook_event_id=event_id
            )
            queued += 1
    if queued:
        logger.warning("Queued %s unapplied webhook event(s) again", queued)
    return queued


def strip_old_webhook_payloads() -> int:
    """Blank the payloads of webhook events older than WEBHOOK_PAYLOAD_RETENTION_DAYS.

    A provider's event carries the customer's name, email and address; once it is
    this old it will not be processed again, so only its id, type, times and error
    are kept.

    Returns:
        The number of events blanked.
    """
    cutoff = timezone.now() - timedelta(days=settings.WEBHOOK_PAYLOAD_RETENTION_DAYS)
    count = (
        WebhookEvent.objects.filter(received_at__lt=cutoff)
        .exclude(payload={})
        .update(payload={})
    )
    if count:
        logger.info("Blanked the payloads of %s webhook event(s)", count)
    return count


def _apply_charge(
    *, payment: Payment, charge: ChargeUpdate, webhook: WebhookEvent
) -> Payment:
    """Apply a refund or a dispute that the provider reports on a paid payment.

    A refund moves the payment to refunded or partially refunded through
    _apply_state, for the same share of what was paid. A dispute is noted on the
    payment and its order and told to the Discord channel; a lost one counts as a
    full refund, since the bank took the money back.
    """
    if charge.refunded_share is not None:
        is_full = charge.refunded_share >= 1
        refunded = (
            payment.paid_amount
            if is_full
            else quantize(payment.paid_amount * charge.refunded_share)
        )
        return _apply_state(
            payment=payment,
            state=CheckoutState(
                status=(
                    Payment.Status.REFUNDED
                    if is_full
                    else Payment.Status.PARTIALLY_REFUNDED
                ),
                amount=refunded,
                currency=payment.currency,
            ),
            webhook=webhook,
        )
    with transaction.atomic():
        payment = _lock_payment(payment_id=payment.pk)
        PaymentEvent.objects.create(
            payment=payment,
            kind=PaymentEvent.Kind.DISPUTED,
            message=" ".join(filter(None, [charge.dispute, charge.dispute_reason])),
            webhook=webhook,
        )
        record_order_dispute(
            order=payment.order, status=charge.dispute, reason=charge.dispute_reason
        )
        notify_payment_disputed(
            payment=payment, status=charge.dispute, reason=charge.dispute_reason
        )
        if charge.dispute != DISPUTE_WON:
            _email_alert(payment=payment, alert=ALERT_DISPUTE)
        logger.info(
            "Payment %s of order %s disputed: %s",
            payment.token,
            payment.order_id,
            charge.dispute,
        )
    if charge.dispute == DISPUTE_LOST:
        return _apply_state(
            payment=payment,
            state=CheckoutState(
                status=Payment.Status.REFUNDED,
                amount=payment.paid_amount,
                currency=payment.currency,
            ),
            webhook=webhook,
        )
    return payment


def _apply_refund(
    *, payment: Payment, state: CheckoutState, webhook: WebhookEvent | None
) -> Payment:
    """Record on the locked payment the refunded total state carries, if it grew.

    The order is told what came back, and the Discord channel too.
    """
    refunded = min(state.amount, payment.paid_amount)
    if refunded <= payment.refunded_amount:
        return payment
    amount = refunded - payment.refunded_amount
    previous = payment.status
    payment.status = state.status
    payment.refunded_amount = refunded
    payment.save(update_fields=["status", "refunded_amount", "last_updated_at"])
    PaymentEvent.objects.create(
        payment=payment,
        kind=PaymentEvent.Kind.REFUNDED,
        amount=amount,
        provider_reference=state.payment_reference,
        webhook=webhook,
    )
    logger.info(
        "Payment %s of order %s: %s -> %s, refunded %s %s",
        payment.token,
        payment.order_id,
        previous,
        payment.status,
        amount,
        payment.currency,
    )
    mark_order_refunded(order=payment.order, amount=amount, total_refunded=refunded)
    notify_payment_problem(payment=payment)
    return payment


def _apply_state(
    *, payment: Payment, state: CheckoutState, webhook: WebhookEvent | None = None
) -> Payment:
    """Move a payment to the state its provider reports, once per state.

    A state the payment cannot advance to, such as a repeat or a late event,
    changes nothing. A payment of the full amount marks its order paid; when that
    order was canceled meanwhile, it stays paid and the Discord channel is told,
    for a person to refund it at the provider. Any other amount is kept as
    partially paid for a person to settle. A refund, which only a person makes at
    the provider, carries the total given back so far, and is applied only when
    that total grew.
    """
    with transaction.atomic():
        payment = _lock_payment(payment_id=payment.pk)
        if payment.status not in ADVANCES.get(state.status, ()):
            return payment
        if state.status in REFUND_STATUSES:
            return _apply_refund(payment=payment, state=state, webhook=webhook)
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
                    "Payment %s arrived for canceled order %s; refund it by hand",
                    payment.token,
                    payment.order_id,
                )
                notify_payment_problem(payment=payment)
                _email_alert(payment=payment, alert=ALERT_LATE)
        elif payment.status in (
            Payment.Status.PARTIALLY_PAID,
            Payment.Status.FAILED,
        ):
            notify_payment_problem(payment=payment)
            if payment.status == Payment.Status.PARTIALLY_PAID:
                _email_alert(payment=payment, alert=ALERT_MISMATCH)
    return payment


def _email_alert(*, payment: Payment, alert: str) -> None:
    """Email the store about money that needs a person, beside the Discord message.

    A Discord message is given up after a few attempts, and these must not be
    missed: money for a canceled order, money that is not the order's total, and
    a dispute that is open or lost. Nothing is sent while STORE_INBOX_EMAIL is
    empty. An email that cannot be made is logged and never undoes the payment's
    change.

    Args:
        payment: The payment, with its order.
        alert: ALERT_LATE, ALERT_MISMATCH or ALERT_DISPUTE.
    """
    if not settings.STORE_INBOX_EMAIL:
        return
    try:
        with transaction.atomic():
            send_email(
                to=settings.STORE_INBOX_EMAIL,
                template="payments/emails/payment_alert",
                context={"payment": payment, "order": payment.order, "alert": alert},
            )
    except Exception:
        logger.exception("Alert email for payment %s was not queued", payment.token)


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
            provider=provider.name, user=None, email=normalize_email(order.email)
        )
    else:
        customer, is_changed = _user_customer(provider=provider.name, user=order.user)
    if is_changed or not customer.provider_reference:
        customer.provider_reference = provider.save_customer(customer=customer)
        customer.save()
    return customer


def _user_customer(*, provider: str, user: User) -> tuple[Customer, bool]:
    """Return the user's customer, unsaved where it changed, and whether it did."""
    email = normalize_email(user.email)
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
