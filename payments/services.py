import logging
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q, QuerySet
from django.db.models.fields.json import KT
from django.utils import timezone

from accounts.models import User
from common.emails import normalize_email
from common.money import quantize
from common.seo import absolute_url
from common.tasks import enqueue_on_commit
from mailer.services import send_email
from notifications.services import (
    notify_payment_disputed,
    notify_payment_problem,
    notify_payment_refusals,
    notify_payment_unmatched,
    notify_webhook_failed,
)
from orders.exceptions import OrderCanceledError
from orders.models import Order, OrderLine
from orders.selectors import get_order_detail
from orders.services import mark_order_paid, mark_order_refunded, record_order_dispute
from payments import tasks
from payments.exceptions import (
    PaymentAmountChangedError,
    PaymentDeclinedError,
    PaymentRefusalsExceededError,
    PaymentUnavailableError,
    UnmatchedChargeError,
)
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent
from payments.providers import get_payment_provider
from payments.providers.base import (
    INVALID_CONFIRMATION_REASON,
    ChargeUpdate,
    CheckoutContents,
    CheckoutDiscount,
    CheckoutItem,
    CheckoutSession,
    CheckoutState,
    OnPagePaymentProvider,
    PaymentProvider,
    PaymentProviderError,
    PaymentRefusedError,
    ResumablePaymentProvider,
    WebhookNotice,
    customer_waiting,
)
from payments.selectors import REFUND_STATUSES, PaymentState, get_latest_payment
from shipping.selectors import HANDLING_DAYS

logger = logging.getLogger(__name__)

DELIVERY_ITEM = "Delivery"
LINE_PHOTO = "picture_jpeg_400"
LOST_WEBHOOK_AFTER = timedelta(minutes=5)
LOST_WEBHOOK_WINDOW = timedelta(days=3)
FAILED_WEBHOOK_WINDOW = timedelta(hours=1)
DISPUTE_LOST = "lost"
DISPUTE_WON = "won"
ALERT_LATE = "late"
ALERT_MISMATCH = "mismatch"
ALERT_DISPUTE = "dispute"
ALERT_DUPLICATE = "duplicate"
ALERT_REFUND_FAILED = "refund_failed"
ALERT_REFUSALS = "refusals"
ALERT_UNMATCHED = "unmatched"
PAYMENT_ALERT_EMAIL = "payments/emails/payment_alert"
STORE_ALERT_EMAIL = "payments/emails/store_alert"
REFUSAL_ALERT_NOTE = "Store alerted to a run of refusals"
REFUND_FAILED_NOTE = "Refund failed"
ATTEMPT_LOCK = 7_021
CUSTOMER_LOCK = 7_022
CHARGE_LOCK = 7_023
REFUSAL_ALERT_LOCK = "refusal-alert"
OPEN_STATUSES = (Payment.Status.PENDING, Payment.Status.PROCESSING)
MONEY_STATUSES = (
    Payment.Status.PAID,
    Payment.Status.PARTIALLY_REFUNDED,
    Payment.Status.REFUNDED,
)
SETTLED_ORDER_STATUSES = (
    Order.PaymentStatus.PAID,
    Order.PaymentStatus.PARTIALLY_REFUNDED,
    Order.PaymentStatus.REFUNDED,
)
REFUNDABLE_STATUSES = {
    Payment.Status.PAID,
    Payment.Status.PARTIALLY_PAID,
    Payment.Status.PARTIALLY_REFUNDED,
}
ADVANCES = {
    Payment.Status.PROCESSING: {Payment.Status.PENDING},
    Payment.Status.EXPIRED: set(OPEN_STATUSES),
    Payment.Status.FAILED: set(OPEN_STATUSES),
    Payment.Status.CANCELED: set(OPEN_STATUSES),
    Payment.Status.PAID: {
        *OPEN_STATUSES,
        Payment.Status.EXPIRED,
        Payment.Status.FAILED,
        Payment.Status.CANCELED,
    },
    Payment.Status.REFUNDED: REFUNDABLE_STATUSES,
    Payment.Status.PARTIALLY_REFUNDED: REFUNDABLE_STATUSES,
}


@customer_waiting()
def start_payment(*, order: Order, success_url: str, cancel_url: str) -> Payment:
    """Create a payment for an unpaid order and open the provider's payment page.

    Args:
        order: Order to pay.
        success_url: Redirect target after payment.
        cancel_url: Redirect target when the customer cancels.

    Returns:
        The pending payment with the page's URL, reference and expiry.

    Raises:
        PaymentUnavailableError: when the page cannot be opened for any reason; the
            payment is marked failed and the order stays unpaid.
    """
    provider = get_payment_provider()
    payment = _create_payment(order=order, provider=provider)
    _open_payment(
        payment=payment,
        opener=lambda customer: provider.start_checkout(
            payment=payment,
            customer=customer,
            contents=_checkout_contents(order=order),
            success_url=success_url,
            cancel_url=cancel_url,
        ),
    )
    logger.info(
        "Payment %s started for order %s: %s %s",
        payment.token,
        order.pk,
        payment.amount,
        payment.currency,
    )
    return payment


@dataclass(frozen=True, slots=True)
class PaymentAttempt:
    """Outcome of charging an order from the store's own page.

    client_secret is set when the customer must still approve the payment in the
    browser, with their bank or wallet. Otherwise the payment is paid or processing.
    """

    payment: Payment
    client_secret: str = ""


@customer_waiting()
def pay_order(
    *, order: Order, confirmation: str, shown_amount: Decimal | None, return_url: str
) -> PaymentAttempt:
    """Create a payment for an unpaid order and charge it from the store's own page.

    An order with nothing to pay is marked paid without the provider.

    Args:
        order: Order to pay.
        confirmation: Token the provider's form gave the browser.
        shown_amount: Total the page showed beside the pay button.
        return_url: Where the customer's bank sends them back to.

    Returns:
        The payment, and the client secret when the customer must approve it.

    Raises:
        PaymentAmountChangedError: when the order's total is not the one shown;
            no payment is created.
        PaymentRefusalsExceededError: when the buyer has PAYMENT_REFUSAL_LIMIT
            payments refused or still open within PAYMENT_REFUSAL_WINDOW_MINUTES;
            no payment is created. The buyer is the order's account, or a guest's
            email.
        PaymentDeclinedError: when the payment method was refused; the payment is
            marked failed. The store is alerted once PAYMENT_REFUSAL_ALERT
            refusals fall within the window, over all customers.
        PaymentUnavailableError: when the provider has no form on the store's page,
            refuses or cannot be reached. The payment is failed if nothing was
            opened; otherwise it stays pending and must be closed with
            close_order_payment before the order is canceled. While the charge
            runs, close_order_payment in another request refuses to close it.
    """
    provider = get_payment_provider()
    if not isinstance(provider, OnPagePaymentProvider):
        raise PaymentUnavailableError()
    if shown_amount != order.total:
        raise PaymentAmountChangedError()
    with _session_lock(namespace=CHARGE_LOCK, key=str(order.pk)):
        payment = _reserve_payment(order=order, provider=provider)
        if not order.total:
            payment = _apply_state(
                payment=payment,
                state=CheckoutState(
                    status=Payment.Status.PAID, currency=order.currency
                ),
            )
            return PaymentAttempt(payment=payment)
        _open_payment(
            payment=payment,
            opener=lambda customer: provider.open_checkout(
                payment=payment, customer=customer
            ),
        )
        try:
            session = provider.confirm_checkout(
                payment=payment, confirmation=confirmation, return_url=return_url
            )
        except PaymentRefusedError as exc:
            _apply_state(
                payment=payment,
                state=CheckoutState(status=Payment.Status.FAILED, reason=exc.reason),
            )
            raise PaymentDeclinedError(detail=exc.customer_message) from exc
        except Exception as exc:
            logger.exception("Could not confirm payment %s", payment.token)
            raise PaymentUnavailableError() from exc
        if session.state is not None:
            payment = _apply_state(payment=payment, state=session.state)
        logger.info(
            "Payment %s started for order %s: %s %s",
            payment.token,
            order.pk,
            payment.amount,
            payment.currency,
        )
        return PaymentAttempt(payment=payment, client_secret=session.client_secret)


def pending_approval(*, order: Order) -> str | None:
    """Return the client secret of an order's payment that awaits bank approval.

    Syncs the order's latest payment with the provider first, while it is open, and
    applies any change through _apply_state: a payment found paid marks its order
    paid. Nothing is canceled at the provider.

    Returns:
        The secret the browser needs to show the bank's step again, when the payment
        is still pending, the provider waits for the customer's approval and the
        payment's expires_at has not passed. None in every other case: no open
        payment, a provider without a form on the store's page, or a payment that is
        paid, processing, refused, closed or out of time.

    Raises:
        PaymentUnavailableError: when the provider refuses or cannot be reached.
    """
    payment = get_latest_payment(order=order)
    if (
        payment is None
        or payment.status not in OPEN_STATUSES
        or not payment.provider_reference
    ):
        return None
    provider = get_payment_provider()
    if not isinstance(provider, ResumablePaymentProvider):
        return None
    try:
        with customer_waiting():
            session = provider.resume_checkout(payment=payment)
    except PaymentProviderError as exc:
        logger.warning("Could not check payment %s: %s", payment.token, exc)
        raise PaymentUnavailableError() from exc
    if session.state is not None:
        payment = _apply_state(payment=payment, state=session.state)
    is_late = payment.expires_at is not None and payment.expires_at <= timezone.now()
    if payment.status != Payment.Status.PENDING or is_late:
        return None
    return session.client_secret or None


def _reserve_payment(*, order: Order, provider: PaymentProvider) -> Payment:
    """Create the order's payment, unless its buyer has used up their attempts.

    The buyer is the order's account, or a guest's email, so attempts a guest makes
    with an account holder's email do not count against the account. Counted are the
    buyer's payments refused by a bank or card within PAYMENT_REFUSAL_WINDOW_MINUTES
    and those still pending, which may yet be refused; a token the provider did not
    know involves no card and is left out. Attempts of one buyer are serialized by an
    advisory lock, so parallel requests cannot each find a free attempt. An order
    with nothing to pay is not counted.

    Raises:
        PaymentRefusalsExceededError: when PAYMENT_REFUSAL_LIMIT is reached.
    """
    if not order.total:
        return _create_payment(order=order, provider=provider)
    if order.user_id:
        key, buyer = f"user:{order.user_id}", Q(order__user_id=order.user_id)
    else:
        email = normalize_email(order.email)
        key, buyer = f"email:{email}", Q(order__user=None, order__email__iexact=email)
    since = timezone.now() - timedelta(minutes=settings.PAYMENT_REFUSAL_WINDOW_MINUTES)
    with transaction.atomic():
        _lock_until_commit(namespace=ATTEMPT_LOCK, key=key)
        payments = Payment.objects.filter(buyer)
        refused = (
            _recent_refusals()
            .filter(payment__in=payments)
            .exclude(message=INVALID_CONFIRMATION_REASON)
            .count()
        )
        pending = payments.filter(
            status=Payment.Status.PENDING, created_at__gte=since
        ).count()
        if refused + pending >= settings.PAYMENT_REFUSAL_LIMIT:
            raise PaymentRefusalsExceededError(
                minutes=settings.PAYMENT_REFUSAL_WINDOW_MINUTES
            )
        return _create_payment(order=order, provider=provider)


def _alert_refusals(*, payment: Payment) -> None:
    """Alert the store when refusals over all customers reach PAYMENT_REFUSAL_ALERT.

    Called inside the transaction that recorded a refusal. Discord and
    STORE_INBOX_EMAIL are told once the window holds that many, then not again for
    PAYMENT_REFUSAL_ALERT_COOLDOWN_MINUTES. The alert is kept as a note on the
    payment that set it off, and an advisory lock makes parallel refusals alert once.
    """
    _lock_until_commit(namespace=ATTEMPT_LOCK, key=REFUSAL_ALERT_LOCK)
    count = _recent_refusals().count()
    if count < settings.PAYMENT_REFUSAL_ALERT:
        return
    quiet_since = timezone.now() - timedelta(
        minutes=settings.PAYMENT_REFUSAL_ALERT_COOLDOWN_MINUTES
    )
    if PaymentEvent.objects.filter(
        kind=PaymentEvent.Kind.NOTE,
        message=REFUSAL_ALERT_NOTE,
        created_at__gte=quiet_since,
    ).exists():
        return
    PaymentEvent.objects.create(
        payment=payment, kind=PaymentEvent.Kind.NOTE, message=REFUSAL_ALERT_NOTE
    )
    minutes = settings.PAYMENT_REFUSAL_WINDOW_MINUTES
    notify_payment_refusals(count=count, minutes=minutes)
    _email_store(
        template=STORE_ALERT_EMAIL,
        context={"alert": ALERT_REFUSALS, "count": count, "minutes": minutes},
        about="payment refusals",
    )
    logger.warning("%s payments refused in the last %s minutes", count, minutes)


def _lock_until_commit(*, namespace: int, key: str) -> None:
    """Take an advisory lock on key that the current transaction holds to its end."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s, hashtext(%s))", [namespace, key]
        )


@contextmanager
def _session_lock(*, namespace: int, key: str) -> Generator[None]:
    """Hold an advisory lock on key outside any transaction, blocking until free."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s, hashtext(%s))", [namespace, key])
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_unlock(%s, hashtext(%s))", [namespace, key]
            )


def _is_charging(*, order: Order) -> bool:
    """Tell whether pay_order is charging the order in another request right now."""
    key = [CHARGE_LOCK, str(order.pk)]
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_try_advisory_lock(%s, hashtext(%s))", key)
        if not cursor.fetchone()[0]:
            return True
        cursor.execute("SELECT pg_advisory_unlock(%s, hashtext(%s))", key)
    return False


def _create_payment(*, order: Order, provider: PaymentProvider) -> Payment:
    """Create the order's pending payment with its first event."""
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
    return payment


def _open_payment(
    *, payment: Payment, opener: Callable[[Customer], CheckoutSession]
) -> None:
    """Open the payment at its provider and store the reference, page and expiry.

    Args:
        payment: A payment just created.
        opener: Opens it at the provider for the order's customer.

    Raises:
        PaymentUnavailableError: when it cannot be opened for any reason; the
            payment is marked failed.
    """
    try:
        customer = _ensure_customer(order=payment.order)
        session = opener(customer)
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


def _recent_refusals() -> QuerySet[PaymentEvent]:
    """Return the refusals by a bank or card within PAYMENT_REFUSAL_WINDOW_MINUTES."""
    since = timezone.now() - timedelta(minutes=settings.PAYMENT_REFUSAL_WINDOW_MINUTES)
    return PaymentEvent.objects.filter(
        kind=PaymentEvent.Kind.FAILED, created_at__gte=since
    ).exclude(message="")


def sync_payment(*, payment: Payment) -> Payment:
    """Fetch an open payment's state from the provider and apply it.

    A payment that is not open is returned unchanged; one without a provider reference
    is marked failed.

    Returns:
        The payment in its current state; its order is marked paid if it was paid in
        full.

    Raises:
        PaymentUnavailableError: when the provider refuses or cannot be reached.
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

    A payment that is not open is returned unchanged; one without a provider reference
    is marked failed.

    Returns:
        The payment in its current state; the caller must check that it is not paid
        or processing before canceling the order.

    Raises:
        PaymentUnavailableError: when the provider refuses or cannot be reached.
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


def close_refused_payment(*, payment: Payment) -> Payment:
    """Close at the provider a payment that was refused after it was opened.

    A refusal in the customer's browser, such as a failed bank approval, leaves the
    payment open at the provider, where its secret could still pay it. A payment
    that is not failed, or has no provider reference, is returned unchanged.

    Returns:
        The payment; paid, with its order, if the provider reports that it was paid
        after all.

    Raises:
        PaymentProviderError: when the provider refuses or cannot be reached.
    """
    if payment.status != Payment.Status.FAILED or not payment.provider_reference:
        return payment
    state = get_payment_provider().expire_checkout(payment=payment)
    return _apply_state(payment=payment, state=state)


@customer_waiting()
def close_order_payment(*, order: Order) -> PaymentState | None:
    """Close the payment page of the order's latest payment.

    Returns:
        None when there is no payment, or the page is closed and nothing was paid, so
        the order can be canceled. Otherwise REFUNDED when money was returned,
        MISMATCH when the amount paid differs from the total, CONFIRMED when paid,
        or CONFIRMING when processing.

    Raises:
        PaymentUnavailableError: when the provider refuses, cannot be reached or
            leaves the page open, or when pay_order is charging the order in another
            request; the order must not be canceled, since it can still be paid.
    """
    payment = get_latest_payment(order=order)
    if payment is None:
        return None
    if _is_charging(order=order):
        logger.info("Payment %s is being charged; left open", payment.token)
        raise PaymentUnavailableError()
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


@customer_waiting()
def sync_order_payment(*, order: Order) -> Order:
    """Sync the latest payment of an unpaid order with the provider.

    Args:
        order: Its status and payment_status are refreshed in place.

    Returns:
        The same order; unchanged when it is not unpaid, has no payment or the
        provider is unavailable.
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
    """Store a verified webhook and queue its processing on commit.

    Idempotent per provider event id; a repeated event is queued again only while it is
    unprocessed.

    Args:
        notice: Event returned by the provider's parse_webhook.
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
    """Apply the payment state carried by a stored webhook.

    Idempotent: a processed event is returned unchanged. A checkout event that matches
    no payment is logged and stamped as processed; when it reports money received, the
    store is alerted by Discord and email, since nobody else will notice it. A refusal
    queues close_refused_payment_task on commit. On any failure the transaction rolls
    back, the error is stored on the event and re-raised, and the first failure is
    reported to Discord.

    Args:
        event: Re-fetched and row-locked inside the call.

    Returns:
        The event, stamped as processed.

    Raises:
        UnmatchedChargeError: when a refund or dispute references an unknown payment,
            such as one whose paid event is not applied yet; the event stays
            unprocessed and is retried.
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
                payment = _apply_state(
                    payment=payment, state=update.state, webhook=event
                )
                if update.state.reason and payment.status == Payment.Status.FAILED:
                    enqueue_on_commit(
                        tasks.close_refused_payment_task, payment_id=payment.pk
                    )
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
                if update.state.status == Payment.Status.PAID:
                    notify_payment_unmatched(event=event, reference=update.reference)
                    _email_store(
                        template=STORE_ALERT_EMAIL,
                        context={
                            "alert": ALERT_UNMATCHED,
                            "reference": update.reference,
                            "event": event,
                        },
                        about=f"webhook {event.event_id}",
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
    """Sync open payments that are past their expiry.

    Returns:
        The number of payments synced; failed ones are skipped until the next run.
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
    """Requeue stored webhooks that were never applied.

    Covers tasks lost after the webhook was stored and acknowledged, such as when Redis
    is down. Events older than LOST_WEBHOOK_AFTER are requeued up to LOST_WEBHOOK_WINDOW
    when they have no error, and up to FAILED_WEBHOOK_WINDOW when processing failed;
    older failures need the admin's "Process again" action. Safe to repeat because
    processing is idempotent.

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
    """Blank webhook payloads older than WEBHOOK_PAYLOAD_RETENTION_DAYS.

    Payloads contain the customer's name, email and address. Only processed events are
    blanked: one that failed keeps its payload until a person has it processed again.
    The event's id, type and times are kept.

    Returns:
        The number of events blanked.
    """
    cutoff = timezone.now() - timedelta(days=settings.WEBHOOK_PAYLOAD_RETENTION_DAYS)
    count = (
        WebhookEvent.objects.filter(received_at__lt=cutoff, processed_at__isnull=False)
        .exclude(payload={})
        .update(payload={})
    )
    if count:
        logger.info("Blanked the payloads of %s webhook event(s)", count)
    return count


def _apply_charge(
    *, payment: Payment, charge: ChargeUpdate, webhook: WebhookEvent
) -> Payment:
    """Apply a refund or dispute reported by the provider to a payment.

    A refund goes through _apply_state, as the refunded share of paid_amount. A dispute
    is recorded on the payment and order and reported to Discord, and by email unless
    won; a lost dispute is applied as a full refund because the bank has taken the money
    back. A refund that failed is noted on the payment, once per refund, and reported by
    Discord and email; the amounts stay as they are for a person to settle.
    """
    if charge.refund_failure:
        return _note_failed_refund(payment=payment, charge=charge, webhook=webhook)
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


def _note_failed_refund(
    *, payment: Payment, charge: ChargeUpdate, webhook: WebhookEvent
) -> Payment:
    """Note a refund the provider could not deliver and alert the store, once."""
    with transaction.atomic():
        payment = _lock_payment(payment_id=payment.pk)
        notes = PaymentEvent.objects.filter(
            payment=payment,
            kind=PaymentEvent.Kind.NOTE,
            provider_reference=charge.refund_reference,
        )
        if charge.refund_reference and notes.exists():
            return payment
        PaymentEvent.objects.create(
            payment=payment,
            kind=PaymentEvent.Kind.NOTE,
            provider_reference=charge.refund_reference,
            message=f"{REFUND_FAILED_NOTE}: {charge.refund_failure}",
            webhook=webhook,
        )
        notify_payment_problem(payment=payment, problem=ALERT_REFUND_FAILED)
        _email_alert(payment=payment, alert=ALERT_REFUND_FAILED)
        logger.warning(
            "Refund %s of payment %s of order %s failed: %s",
            charge.refund_reference,
            payment.token,
            payment.order_id,
            charge.refund_failure,
        )
    return payment


def _apply_refund(
    *, payment: Payment, state: CheckoutState, webhook: WebhookEvent | None
) -> Payment:
    """Apply a cumulative refund to the locked payment and its order, if it grew.

    The order is left alone when another payment paid it first: this one was a second
    payment of the same order, and returning it settles nothing on the order.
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
    if not _is_second_payment(payment=payment):
        mark_order_refunded(order=payment.order, amount=amount, total_refunded=refunded)
    notify_payment_problem(payment=payment)
    return payment


def _is_second_payment(*, payment: Payment) -> bool:
    """Return whether another payment brought money in for the order before this one."""
    if payment.completed_at is None:
        return False
    return (
        Payment.objects.filter(
            order_id=payment.order_id,
            status__in=MONEY_STATUSES,
            completed_at__lt=payment.completed_at,
        )
        .exclude(pk=payment.pk)
        .exists()
    )


def _apply_state(
    *, payment: Payment, state: CheckoutState, webhook: WebhookEvent | None = None
) -> Payment:
    """Move a payment to the state reported by its provider, under a row lock.

    The only place a payment changes status. Idempotent: a state not allowed by
    ADVANCES, such as a repeated or late event, changes nothing. Locks the payment, then
    its order.

    A payment of the exact amount and currency marks its order paid; if the order was
    canceled meanwhile, or another payment already paid it, the payment stays paid and
    the store is alerted to refund it manually. Any other amount becomes partially
    paid, for manual settlement. A refund state carries the cumulative refunded amount
    and applies only when that grew.

    A failure is reported to Discord unless the state carries a reason: then the
    customer's payment method was refused, which is theirs to fix, and the reason is
    kept on the payment's event. Such a refusal is also recorded on a payment already
    canceled, since the provider's cancellation can arrive first, and it counts
    towards the store's alert on a run of refusals.
    A payment canceled or refused while it was processing is reported too: the
    customer was told it was being confirmed.
    """
    with transaction.atomic():
        payment = _lock_payment(payment_id=payment.pk)
        allowed = ADVANCES.get(state.status, set())
        if state.status == Payment.Status.FAILED and state.reason:
            allowed = allowed | {Payment.Status.CANCELED}
        if payment.status not in allowed:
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
            message=state.reason,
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
            _settle_order(payment=payment)
        elif (
            payment.status == Payment.Status.PARTIALLY_PAID
            or (payment.status == Payment.Status.FAILED and not state.reason)
            or (
                payment.status in (Payment.Status.CANCELED, Payment.Status.FAILED)
                and previous == Payment.Status.PROCESSING
            )
        ):
            notify_payment_problem(payment=payment)
            if payment.status == Payment.Status.PARTIALLY_PAID:
                _email_alert(payment=payment, alert=ALERT_MISMATCH)
        if payment.status == Payment.Status.FAILED and state.reason:
            _alert_refusals(payment=payment)
    return payment


def _settle_order(*, payment: Payment) -> None:
    """Mark the order of a payment just paid in full as paid, under the order's lock.

    An order that another payment already paid, even if since refunded, is left as it
    is, and one canceled meanwhile stays canceled: either way the payment stays paid
    and the store is alerted, by Discord and email, to refund it by hand.
    """
    order = Order.objects.select_for_update().get(pk=payment.order_id)
    if (
        order.status != Order.Status.CANCELED
        and order.payment_status in SETTLED_ORDER_STATUSES
    ):
        logger.warning(
            "Payment %s paid order %s a second time; refund it by hand",
            payment.token,
            payment.order_id,
        )
        notify_payment_problem(payment=payment, problem=ALERT_DUPLICATE)
        _email_alert(payment=payment, alert=ALERT_DUPLICATE)
        return
    try:
        mark_order_paid(order=order)
    except OrderCanceledError:
        logger.warning(
            "Payment %s arrived for canceled order %s; refund it by hand",
            payment.token,
            payment.order_id,
        )
        notify_payment_problem(payment=payment)
        _email_alert(payment=payment, alert=ALERT_LATE)


def _email_alert(*, payment: Payment, alert: str) -> None:
    """Email STORE_INBOX_EMAIL about a payment that needs manual action.

    Backs up the Discord message, which is dropped after a few attempts.
    """
    _email_store(
        template=PAYMENT_ALERT_EMAIL,
        context={"payment": payment, "order": payment.order, "alert": alert},
        about=f"payment {payment.token}",
    )


def _email_store(*, template: str, context: Mapping[str, Any], about: str) -> None:
    """Email STORE_INBOX_EMAIL an alert; about names its subject in the log.

    Skipped while the setting is empty. Runs in a savepoint, so a failure is logged
    without rolling back the change that caused the alert.
    """
    if not settings.STORE_INBOX_EMAIL:
        return
    try:
        with transaction.atomic():
            send_email(
                to=settings.STORE_INBOX_EMAIL, template=template, context=context
            )
    except Exception:
        logger.exception("Alert email about %s was not queued", about)


def _lock_payment(*, payment_id: int) -> Payment:
    """Return the payment re-fetched with its order; only the payment row is locked."""
    return (
        Payment.objects.select_for_update(of=("self",))
        .select_related("order")
        .get(pk=payment_id)
    )


def _checkout_contents(*, order: Order) -> CheckoutContents:
    """Build the payment page's contents: order lines, delivery and discount.

    Each line carries its variant, SKU and the product's first photo. Delivery is listed
    whenever the order ships, free or not, with the arrival window the store promised:
    HANDLING_DAYS plus the slowest parcel's transit. Falls back to a single item for the
    whole order when these do not add up to the order's total, so the amount charged
    always equals the total.
    """
    detail = get_order_detail(order=order)
    window: tuple[int | None, int | None] = (None, None)
    if detail.min_delivery_days is not None and detail.max_delivery_days is not None:
        window = (
            HANDLING_DAYS[0] + detail.min_delivery_days,
            HANDLING_DAYS[1] + detail.max_delivery_days,
        )
    contents = CheckoutContents(
        items=[
            CheckoutItem(
                name=line.product_name,
                unit_amount=line.unit_price,
                quantity=line.quantity,
                description=line.variant_name,
                image_url=_line_photo(line=line),
                sku=line.sku,
            )
            for line in detail.lines
        ],
        delivery=(
            CheckoutItem(
                name=DELIVERY_ITEM, unit_amount=order.shipping_price, quantity=1
            )
            if order.shipping_price or order.shipping_address_id is not None
            else None
        ),
        discount=(
            CheckoutDiscount(code=order.discount_code, amount=order.discount_amount)
            if order.discount_amount
            else None
        ),
        min_delivery_days=window[0],
        max_delivery_days=window[1],
    )
    if contents.total != order.total:
        return CheckoutContents(
            items=[
                CheckoutItem(name=f"Order {order}", unit_amount=order.total, quantity=1)
            ]
        )
    return contents


def _line_photo(*, line: OrderLine) -> str:
    """Return the absolute URL of the line's product photo, the one the cart shows.

    Args:
        line: Line with its variant, product and product images loaded.

    Returns:
        The URL of the first photo's LINE_PHOTO rendition; empty when the variant was
        deleted or the product has no photo.
    """
    if line.variant is None:
        return ""
    image = next(iter(line.variant.product.images.all()), None)
    if image is None:
        return ""
    return absolute_url(getattr(image, LINE_PHOTO).url)


def _ensure_customer(*, order: Order) -> Customer:
    """Return the buyer's customer, created or updated at the provider if needed.

    Guests have one customer per email, accounts one per user; an account with a
    confirmed email takes over the guest customer of that email. Changes to an account's
    customer are stored only after the provider accepts them. An advisory lock per buyer
    is held across the provider call, so two first payments at once make one customer.

    Raises:
        PaymentProviderError: when the provider refuses or cannot be reached.
    """
    provider = get_payment_provider()
    email = normalize_email(order.email)
    key = f"user:{order.user_id}" if order.user_id else f"email:{email}"
    with _session_lock(namespace=CUSTOMER_LOCK, key=key):
        if order.user is None:
            is_changed = False
            customer, _ = Customer.objects.get_or_create(
                provider=provider.name, user=None, email=email
            )
        else:
            customer, is_changed = _user_customer(
                provider=provider.name, user=order.user
            )
        if is_changed or not customer.provider_reference:
            customer.provider_reference = provider.save_customer(customer=customer)
            customer.save()
    return customer


def _user_customer(*, provider: str, user: User) -> tuple[Customer, bool]:
    """Return the user's customer and whether it has unsaved changes."""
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
