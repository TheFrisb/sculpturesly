import logging
from collections.abc import Iterable
from contextlib import suppress
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.models import Address, User
from accounts.services import copy_address, save_first_address
from analytics.services import forget_order_visitor, queue_purchase_reports
from analytics.tasks import capture_refund_task
from cart.exceptions import (
    CartGoneError,
    ProductUnavailableError,
    QuantityUnavailableError,
)
from cart.models import Cart
from cart.selectors import (
    CartSummary,
    CartTotals,
    get_cart_email,
    get_cart_summary,
    get_cart_totals,
)
from cart.services import add_to_cart, empty_ordered_lines, set_checkout_details
from common.emails import normalize_email
from common.money import ZERO, format_money
from common.tasks import enqueue_on_commit
from discounts.models import VoucherUse
from mailer.services import send_email
from notifications.services import notify_order_paid, notify_withdrawal_received
from orders.exceptions import (
    DeliveryUnavailableError,
    EmailRequiredError,
    EmptyCartError,
    FulfillmentNotPendingError,
    FulfillmentNotShippedError,
    OrderCanceledError,
    OrderNotPaidError,
    OrderPaidError,
    ShippingAddressRequiredError,
)
from orders.models import Fulfillment, FulfillmentLine, Order, OrderEvent, OrderLine
from orders.selectors import (
    SHIPPABLE_PAYMENT_STATUSES,
    WITHDRAWAL_MESSAGE,
    abandoned_after,
)
from shipping.selectors import ShippingQuote
from suppliers.models import StockMovement
from suppliers.services import allocate_stock, deallocate_stock, fulfill_stock

logger = logging.getLogger(__name__)

AGREED_DELIVERY = "Agreed in a quote"
WITHDRAWN_ORDER_MESSAGE = "Customer returned to the quote."
STALE_ORDER_MESSAGE = "Not paid in time."
REOPENED_ORDER_MESSAGE = "Customer returned to checkout."
RESTORED_ORDER_MESSAGE = "Customer returned to checkout; cart given back."
PAYMENT_PENDING = "pending"
PAYMENT_PROCESSING = "processing"
PAYMENT_RECEIVED = (PAYMENT_PROCESSING, "partially_paid", "paid", "partially_refunded")
PAYMENT_TAKEN = ("partially_paid", "paid", "partially_refunded", "refunded")
REFUNDABLE_PAYMENT_STATUSES = SHIPPABLE_PAYMENT_STATUSES
LEFT_STATUSES = (
    Fulfillment.Status.SHIPPED,
    Fulfillment.Status.DELIVERED,
    Fulfillment.Status.RETURNED,
)


def place_order(*, cart: Cart, user: User | None = None) -> Order:
    """Convert the cart into an unpaid order and reserve its stock.

    Runs in one transaction that locks the cart, then the voucher, then the stock
    rows. The cart is deleted, unless it holds pieces the checkout has no delivery
    price for: those are left out of the order and stay in it.

    Args:
        cart: Needs an email, its own or its user's, and a shipping address when a
            line needs shipping. Its own addresses move to the order; a user's saved
            address is copied.
        user: Who places the order, for a cart that belongs to no account, such as
            that of a quote.

    Returns:
        The order, unconfirmed and unpaid, with its lines, its voucher use and one
        pending fulfillment per supplier. total is the subtotal less the discount
        plus delivery. A user without a saved address gets the delivery address as
        their default.

    Raises:
        EmptyCartError: when the cart has no lines.
        CartGoneError: when the cart no longer exists, such as after it was ordered.
        EmailRequiredError: when neither the cart nor its user has an email.
        BusinessError: when the discount code breaks a rule of get_voucher_discount.
        ProductUnavailableError: when a product is not published.
        QuantityUnavailableError: when a line exceeds stock; params carry
            available.
        ShippingAddressRequiredError: when a line needs shipping and the cart has
            no shipping address.
        DeliveryUnavailableError: when no shipping method can deliver a supplier's
            items to the address.
    """
    with transaction.atomic():
        cart = _lock_cart(cart_id=cart.pk)
        buyer = cart.user or user
        summary = get_cart_summary(
            cart=cart, lock=True, is_orderable=True, is_shown=False
        )
        if not summary.lines:
            raise EmptyCartError()
        email = get_cart_email(cart=cart)
        if not email:
            raise EmailRequiredError()
        discount = summary.discount
        if discount is not None and discount.error is not None:
            raise discount.error
        totals = _price_cart(
            summary=summary,
            country=cart.shipping_address.country if cart.shipping_address else "",
        )
        if totals.plan.items and cart.shipping_address is None:
            raise ShippingAddressRequiredError()
        shipping_address = order_address(address=cart.shipping_address)
        billing_address = (
            order_address(address=cart.billing_address) or shipping_address
        )
        if buyer and shipping_address:
            save_first_address(user=buyer, address=shipping_address)
        order = Order.objects.create(
            user=buyer,
            email=normalize_email(email),
            shipping_address=shipping_address,
            billing_address=billing_address,
            subtotal=summary.subtotal,
            discount_code=discount.code if discount else "",
            discount_amount=discount.amount if discount else ZERO,
            shipping_price=totals.shipping.price,
            total=totals.total,
            customer_note=cart.customer_note,
        )
        order_lines = _create_order_lines(order=order, summary=summary)
        _create_fulfillments(
            order=order, order_lines=order_lines, shipping=totals.shipping
        )
        if discount is not None and discount.voucher is not None:
            VoucherUse.objects.create(voucher=discount.voucher, order=order, user=buyer)
        OrderEvent.objects.create(order=order, kind=OrderEvent.Kind.PLACED, user=buyer)
        empty_ordered_lines(
            cart=cart, waiting=[priced.line for priced in summary.waiting]
        )
    logger.info(
        "Order %s placed: total %s %s, %s line(s), voucher %s, user %s",
        order.pk,
        order.total,
        order.currency,
        len(order_lines),
        order.discount_code or "none",
        order.user_id or "guest",
    )
    return order


def mark_order_paid(*, order: Order) -> Order:
    """Mark the order paid and queue its emails, notification and purchase reports.

    Idempotent: an order already paid is returned unchanged, and so is one refunded
    since, in part or after something shipped, which a second payment must not turn
    back into paid. The store's email goes to NEW_ORDER_EMAIL and is skipped while
    that setting is empty.

    Args:
        order: Re-fetched and row-locked inside the call.

    Returns:
        The locked, re-fetched order, unfulfilled, or fulfilled when it has nothing
        to ship.

    Raises:
        OrderCanceledError: when the order is canceled, also by a full refund before
            anything shipped, so the payment must be refunded manually; params carry
            order.
    """
    with transaction.atomic():
        order = _lock_order(order_id=order.pk)
        if order.payment_status == Order.PaymentStatus.PAID:
            return order
        if order.status == Order.Status.CANCELED:
            raise OrderCanceledError(order=order)
        if order.payment_status != Order.PaymentStatus.UNPAID:
            return order
        order.payment_status = Order.PaymentStatus.PAID
        order.status = _fulfillment_status(order=order)
        order.save(update_fields=["payment_status", "status", "last_updated_at"])
        OrderEvent.objects.create(order=order, kind=OrderEvent.Kind.PAID)
        _send_order_email(order=order, template="order_confirmation")
        if settings.NEW_ORDER_EMAIL:
            send_email(
                to=settings.NEW_ORDER_EMAIL,
                template="orders/emails/new_order",
                context={"order": order},
            )
        queue_purchase_reports(order=order)
        notify_order_paid(order=order)
        logger.info("Order %s paid, now %s", order.pk, order.status)
    return order


def cancel_order(
    *,
    order: Order,
    user: User | None = None,
    message: str = "",
    reason: Order.CancelReason | None = None,
) -> Order:
    """Cancel an unpaid order, release its stock and voucher use, email the customer.

    Idempotent: an order already canceled is returned unchanged. No email is sent when
    one of its payments took money, even if refunded, because the email states that
    nothing was charged.

    Args:
        order: Re-fetched and row-locked inside the call.
        user: User stored on the event; None for the sweep.
        message: Text stored on the event for staff.
        reason: Stored on the order; UNPAID adds a link back to checkout to the email
            and lets reopen_checkout restore the cart once. None for a manual
            cancellation.

    Returns:
        The locked, re-fetched order, canceled together with its fulfillments.

    Raises:
        OrderPaidError: when the order is no longer unpaid; params carry order.
        InsufficientStockError: when a stock row holds fewer reserved units than
            the order reserved on it.
    """
    with transaction.atomic():
        order = _lock_order(order_id=order.pk)
        if order.status == Order.Status.CANCELED:
            return order
        if order.payment_status != Order.PaymentStatus.UNPAID:
            raise OrderPaidError(order=order)
        _cancel_order(order=order, user=user, message=message, reason=reason)
        took_money = Order.objects.filter(
            pk=order.pk, payments__status__in=PAYMENT_TAKEN
        ).exists()
        if not took_money:
            _send_order_email(
                order=order,
                template="order_canceled",
                is_abandoned=reason == Order.CancelReason.UNPAID,
            )
    return order


def reopen_checkout(*, order: Order) -> Cart:
    """Cancel an unpaid order and restore its lines and details to a cart.

    An order already canceled by the unpaid-order sweep is restored once, without
    being canceled again. Locks the order, then the user's cart, then the stock rows;
    place_order also locks the cart before stock, which prevents a deadlock.

    Args:
        order: Re-fetched and row-locked inside the call.

    Returns:
        The cart with the order's email, note, discount code, lines and copies of its
        addresses: the user's cart, with quantities added to existing lines, or a new
        guest cart whose token the caller must store in the session. A line is
        skipped when its variant was deleted, its product is unpublished or the
        summed quantity exceeds stock.

    Raises:
        OrderCanceledError: when the order was canceled other than by the sweep, or
            its cart was already restored; params carry order.
        OrderPaidError: when the order is no longer unpaid; params carry order.
        InsufficientStockError: when a stock row holds fewer reserved units than
            the order reserved on it.
    """
    with transaction.atomic():
        order = _lock_order(order_id=order.pk)
        cart = None
        if order.user is not None:
            cart, _ = Cart.objects.get_or_create(user=order.user)
            cart = _lock_cart(cart_id=cart.pk)
        if order.status == Order.Status.CANCELED:
            if not _is_restorable(order=order):
                raise OrderCanceledError(order=order)
            order.cart_restored_at = timezone.now()
            order.save(update_fields=["cart_restored_at", "last_updated_at"])
            OrderEvent.objects.create(
                order=order,
                kind=OrderEvent.Kind.NOTE,
                message=RESTORED_ORDER_MESSAGE,
                user=order.user,
            )
        elif order.payment_status != Order.PaymentStatus.UNPAID:
            raise OrderPaidError(order=order)
        else:
            _cancel_order(
                order=order,
                user=order.user,
                message=REOPENED_ORDER_MESSAGE,
                reason=Order.CancelReason.REOPENED,
            )
        if cart is None:
            cart = Cart.objects.create()
        lines = list(
            OrderLine.objects.filter(order=order)
            .select_related("variant__product__product_type")
            .order_by("pk")
        )
        restored = 0
        for line in lines:
            if line.variant is not None:
                with suppress(ProductUnavailableError, QuantityUnavailableError):
                    add_to_cart(cart=cart, variant=line.variant, quantity=line.quantity)
                    restored += 1
        shipping_address = order.shipping_address
        billing_address = order.billing_address
        if billing_address == shipping_address:
            billing_address = None
        set_checkout_details(
            cart=cart,
            email=order.email,
            shipping_address=(
                copy_address(address=shipping_address) if shipping_address else None
            ),
            billing_address=(
                copy_address(address=billing_address) if billing_address else None
            ),
            customer_note=order.customer_note,
        )
        if order.discount_code:
            cart.discount_code = order.discount_code
            cart.save(update_fields=["discount_code", "last_updated_at"])
    logger.info(
        "Order %s given back as cart %s with %s of %s line(s)",
        order.pk,
        cart.pk,
        restored,
        len(lines),
    )
    return cart


def withdraw_order(*, order: Order) -> Order:
    """Cancel an unpaid order whose customer returned to its quote, without an email.

    Its pieces and prices are the quote's, so no cart is given back, now or later.
    Idempotent: an order already canceled only loses its way back to a cart.

    Args:
        order: Re-fetched and row-locked inside the call.

    Raises:
        OrderPaidError: when the order is no longer unpaid; params carry order.
        InsufficientStockError: when a stock row holds fewer reserved units than
            the order reserved on it.
    """
    with transaction.atomic():
        order = _lock_order(order_id=order.pk)
        if order.payment_status != Order.PaymentStatus.UNPAID:
            raise OrderPaidError(order=order)
        if order.status != Order.Status.CANCELED:
            _cancel_order(
                order=order,
                user=order.user,
                message=WITHDRAWN_ORDER_MESSAGE,
                reason=Order.CancelReason.REOPENED,
            )
        if order.cart_restored_at is None:
            order.cart_restored_at = timezone.now()
            order.save(update_fields=["cart_restored_at", "last_updated_at"])
    return order


def mark_order_refunded(
    *, order: Order, amount: Decimal, total_refunded: Decimal
) -> Order:
    """Record a refund on a paid order and queue its analytics event.

    A full refund cancels the pending fulfillments and releases their stock; the order
    is canceled too when nothing has shipped. A partial refund changes only the payment
    status, so the order can still ship.

    Args:
        order: Re-fetched and row-locked inside the call.
        amount: Amount of this refund.
        total_refunded: Cumulative refunds on the order, including this one.

    Returns:
        The locked, re-fetched order; unchanged when it is not paid or partially
        refunded.
    """
    with transaction.atomic():
        order = _lock_order(order_id=order.pk)
        if order.payment_status not in REFUNDABLE_PAYMENT_STATUSES:
            return order
        is_full = total_refunded >= order.total
        order.payment_status = (
            Order.PaymentStatus.REFUNDED
            if is_full
            else Order.PaymentStatus.PARTIALLY_REFUNDED
        )
        fields = ["payment_status", "last_updated_at"]
        if is_full:
            _release_pending_fulfillments(order=order)
            if Fulfillment.objects.filter(
                order=order, status__in=LEFT_STATUSES
            ).exists():
                order.status = _fulfillment_status(order=order)
            else:
                order.status = Order.Status.CANCELED
            fields.append("status")
        order.save(update_fields=fields)
        OrderEvent.objects.create(
            order=order, kind=OrderEvent.Kind.REFUNDED, message=format_money(amount)
        )
        enqueue_on_commit(
            capture_refund_task,
            order_id=order.pk,
            amount=str(amount),
            total_refunded=str(total_refunded),
        )
    logger.info(
        "Order %s refunded %s %s, %s in all; now %s and %s",
        order.pk,
        amount,
        order.currency,
        total_refunded,
        order.payment_status,
        order.status,
    )
    return order


def record_order_dispute(*, order: Order, status: str, reason: str = "") -> Order:
    """Record a payment dispute as an event on the order.

    Args:
        status: Dispute status at the provider, such as needs_response, won or lost.
        reason: Reason given by the bank, if any.
    """
    OrderEvent.objects.create(
        order=order,
        kind=OrderEvent.Kind.DISPUTED,
        message=" ".join(filter(None, [status, reason])),
    )
    logger.info("Order %s payment disputed: %s", order.pk, status)
    return order


def receive_withdrawal(
    *, name: str, email: str, order_number: str, pieces: str = ""
) -> datetime:
    """Record that a buyer withdraws from a contract, and send them the receipt.

    The receipt repeats what they sent with the date and time, as the law asks, and the
    store's inbox gets the same. The withdrawal is noted on the order when its number
    and email address belong together. When they do not, it counts all the same: the
    store's email says so, and the buyer is told nothing about the order.

    Args:
        order_number: As typed, with or without the leading #.
        pieces: What goes back, in the buyer's words; empty for the whole order.

    Returns:
        When the withdrawal was received.
    """
    received_at = timezone.now()
    order = _find_buyer_order(number=order_number, email=email)
    context = {
        "name": name,
        "email": normalize_email(email),
        "order_number": order_number.lstrip("#"),
        "pieces": pieces,
        "received_at": received_at,
        "order": order,
    }
    with transaction.atomic():
        if order is not None:
            OrderEvent.objects.create(
                order=order, kind=OrderEvent.Kind.NOTE, message=WITHDRAWAL_MESSAGE
            )
        send_email(
            to=email, template="orders/emails/withdrawal_receipt", context=context
        )
        send_email(
            to=settings.STORE_INBOX_EMAIL,
            template="orders/emails/new_withdrawal",
            context=context,
        )
    notify_withdrawal_received(order=order)
    logger.info("Withdrawal received for order %s", order.pk if order else "unknown")
    return received_at


def claim_guest_orders(*, user: User) -> int:
    """Assign guest orders placed with the user's email address to the user.

    Does nothing while the user's email is unconfirmed.

    Returns:
        The number of orders claimed.
    """
    if user.email_verified_at is None:
        return 0
    claimed = Order.objects.filter(user=None, email=normalize_email(user.email)).update(
        user=user, last_updated_at=timezone.now()
    )
    if claimed:
        logger.info("User %s claimed %s guest order(s)", user.pk, claimed)
    return claimed


def cancel_stale_orders() -> list[Order]:
    """Cancel abandoned unpaid orders and release their stock.

    An order is abandoned when it is older than abandoned_after() and has no pending
    payment; past ORDER_UNPAID_TTL_HOURS a pending payment no longer protects it. Orders
    with a payment that is processing, or that holds money not fully refunded, are
    excluded. An order that cannot be canceled is skipped, and logged unless it was paid
    meanwhile.

    Returns:
        The orders canceled.
    """
    now = timezone.now()
    stale = (
        Order.objects.filter(
            status=Order.Status.UNCONFIRMED,
            payment_status=Order.PaymentStatus.UNPAID,
            created_at__lt=now - abandoned_after(),
        )
        .exclude(payments__status__in=PAYMENT_RECEIVED)
        .exclude(
            created_at__gte=now - timedelta(hours=settings.ORDER_UNPAID_TTL_HOURS),
            payments__status=PAYMENT_PENDING,
        )
    )
    canceled = []
    for order in stale:
        try:
            canceled.append(
                cancel_order(
                    order=order,
                    message=STALE_ORDER_MESSAGE,
                    reason=Order.CancelReason.UNPAID,
                )
            )
        except OrderPaidError:
            continue
        except Exception:
            logger.exception("Could not cancel stale order %s", order.pk)
    return canceled


def ship_fulfillment(
    *,
    fulfillment: Fulfillment,
    carrier: str = "",
    tracking_number: str = "",
    tracking_url: str = "",
    user: User | None = None,
) -> Fulfillment:
    """Mark a pending fulfillment as shipped, consume its stock and email tracking.

    Args:
        fulfillment: Refreshed inside the call, under the order's row lock.
        carrier: Carrier name; empty keeps the stored value.
        tracking_number: Empty keeps the stored value.
        tracking_url: Carrier's tracking page; empty keeps the stored value.
        user: Staff member stored on the event.

    Returns:
        The shipped fulfillment; its order becomes partially fulfilled or fulfilled.

    Raises:
        OrderCanceledError: when the order is canceled; params carry order.
        OrderNotPaidError: when the order is not paid; params carry order.
        FulfillmentNotPendingError: when it already shipped or was canceled;
            params carry fulfillment.
        InsufficientStockError: when a stock row holds fewer reserved units than
            the fulfillment ships from it.
    """
    with transaction.atomic():
        order = _lock_order(order_id=fulfillment.order_id)
        fulfillment.refresh_from_db()
        if order.status == Order.Status.CANCELED:
            raise OrderCanceledError(order=order)
        if order.payment_status not in SHIPPABLE_PAYMENT_STATUSES:
            raise OrderNotPaidError(order=order)
        if fulfillment.status != Fulfillment.Status.PENDING:
            raise FulfillmentNotPendingError(fulfillment=fulfillment)
        lines = list(
            FulfillmentLine.objects.filter(fulfillment=fulfillment)
            .select_related("order_line", "stock__variant")
            .order_by("stock_id")
        )
        reserved = _reserved_stock_ids(order=order, lines=lines)
        for line in lines:
            if line.stock_id in reserved:
                fulfill_stock(
                    stock=line.stock,
                    quantity=line.quantity,
                    reference=f"fulfillment:{fulfillment.pk}",
                )
            OrderLine.objects.filter(pk=line.order_line_id).update(
                quantity_fulfilled=F("quantity_fulfilled") + line.quantity
            )
        fulfillment.status = Fulfillment.Status.SHIPPED
        fulfillment.shipped_at = timezone.now()
        fulfillment.carrier = carrier or fulfillment.carrier
        fulfillment.tracking_number = tracking_number or fulfillment.tracking_number
        fulfillment.tracking_url = tracking_url or fulfillment.tracking_url
        fulfillment.save(
            update_fields=[
                "status",
                "shipped_at",
                "carrier",
                "tracking_number",
                "tracking_url",
                "last_updated_at",
            ]
        )
        order.status = _fulfillment_status(order=order)
        order.save(update_fields=["status", "last_updated_at"])
        OrderEvent.objects.create(
            order=order,
            kind=OrderEvent.Kind.FULFILLMENT_SHIPPED,
            message=f"{fulfillment.carrier} {fulfillment.tracking_number}".strip(),
            user=user,
        )
        _send_order_email(
            order=order,
            template="fulfillment_shipped",
            fulfillment=fulfillment,
            lines=lines,
        )
    logger.info(
        "Fulfillment %s of order %s shipped, order now %s",
        fulfillment.pk,
        order.pk,
        order.status,
    )
    return fulfillment


def deliver_fulfillment(
    *, fulfillment: Fulfillment, user: User | None = None
) -> Fulfillment:
    """Mark a shipped fulfillment as delivered.

    Args:
        fulfillment: Refreshed inside the call, under the order's row lock.
        user: Staff member stored on the event.

    Raises:
        FulfillmentNotShippedError: when its status is not shipped; params carry
            fulfillment.
    """
    with transaction.atomic():
        order = _lock_order(order_id=fulfillment.order_id)
        fulfillment.refresh_from_db()
        if fulfillment.status != Fulfillment.Status.SHIPPED:
            raise FulfillmentNotShippedError(fulfillment=fulfillment)
        fulfillment.status = Fulfillment.Status.DELIVERED
        fulfillment.save(update_fields=["status", "last_updated_at"])
        OrderEvent.objects.create(
            order=order, kind=OrderEvent.Kind.FULFILLMENT_DELIVERED, user=user
        )
    logger.info("Fulfillment %s of order %s delivered", fulfillment.pk, order.pk)
    return fulfillment


def order_address(*, address: Address | None) -> Address | None:
    """Return the address for an order to keep: a user's saved one is copied.

    An address without an owner, such as the cart's own, is returned unchanged.
    """
    if address is None or address.user_id is None:
        return address
    return copy_address(address=address)


def _find_buyer_order(*, number: str, email: str) -> Order | None:
    """Return the order with a typed number, if it was placed with the address."""
    digits = number.strip().lstrip("#")
    if not (digits.isascii() and digits.isdigit()):
        return None
    return Order.objects.filter(pk=digits, email=normalize_email(email)).first()


def _lock_cart(*, cart_id: int) -> Cart:
    """Return the cart re-fetched and row-locked; raise CartGoneError if deleted."""
    cart = Cart.objects.select_for_update().filter(pk=cart_id).first()
    if cart is None:
        raise CartGoneError()
    return cart


def _lock_order(*, order_id: int) -> Order:
    """Return the order re-fetched and row-locked until commit."""
    return Order.objects.select_for_update().get(pk=order_id)


def _cancel_order(
    *,
    order: Order,
    user: User | None,
    message: str,
    reason: Order.CancelReason | None = None,
) -> None:
    """Cancel the locked order and its fulfillments; release stock and voucher use."""
    _release_pending_fulfillments(order=order)
    VoucherUse.objects.filter(order=order).delete()
    forget_order_visitor(order=order)
    order.status = Order.Status.CANCELED
    order.cancel_reason = reason or ""
    order.save(update_fields=["status", "cancel_reason", "last_updated_at"])
    OrderEvent.objects.create(
        order=order, kind=OrderEvent.Kind.CANCELED, message=message, user=user
    )
    logger.info("Order %s canceled: %s", order.pk, message or "no reason given")


def _release_pending_fulfillments(*, order: Order) -> None:
    """Cancel the locked order's pending fulfillments and release their stock."""
    lines = list(
        FulfillmentLine.objects.filter(
            fulfillment__order=order, fulfillment__status=Fulfillment.Status.PENDING
        )
        .select_related("stock")
        .order_by("stock_id")
    )
    reserved = _reserved_stock_ids(order=order, lines=lines)
    for line in lines:
        if line.stock_id in reserved:
            deallocate_stock(
                stock=line.stock,
                quantity=line.quantity,
                reference=f"order:{order.pk}",
            )
    Fulfillment.objects.filter(order=order, status=Fulfillment.Status.PENDING).update(
        status=Fulfillment.Status.CANCELED, last_updated_at=timezone.now()
    )


def _reserved_stock_ids(*, order: Order, lines: Iterable[FulfillmentLine]) -> set[int]:
    """Return the lines' stock rows on which the order reserved units.

    Read from the movements, because a variant's track_inventory may have changed
    since the order was placed.
    """
    return set(
        StockMovement.objects.filter(
            stock__in=[line.stock_id for line in lines],
            reason=StockMovement.Reason.ALLOCATE,
            reference=f"order:{order.pk}",
        ).values_list("stock_id", flat=True)
    )


def _is_restorable(*, order: Order) -> bool:
    """Return whether the sweep canceled the order and its cart is not yet restored."""
    return (
        order.payment_status == Order.PaymentStatus.UNPAID
        and order.cancel_reason == Order.CancelReason.UNPAID
        and order.cart_restored_at is None
    )


def _price_cart(*, summary: CartSummary, country: str) -> CartTotals:
    """Lock the stock rows of the cart's variants, then plan stock and delivery.

    Raises:
        ProductUnavailableError or QuantityUnavailableError.
    """
    for priced in summary.lines:
        if not priced.line.variant.product.is_published:
            raise ProductUnavailableError(variant=priced.line.variant)
    totals = get_cart_totals(summary=summary, country=country, lock=True)
    for priced in summary.lines:
        shortage = totals.plan.shortages.get(priced.line.variant_id, 0)
        if shortage:
            raise QuantityUnavailableError(
                available=priced.line.quantity - shortage, variant=priced.line.variant
            )
    return totals


def _create_order_lines(*, order: Order, summary: CartSummary) -> list[OrderLine]:
    """Create one order line per cart line, copying names, SKU and current price."""
    return OrderLine.objects.bulk_create(
        [
            OrderLine(
                order=order,
                variant=priced.line.variant,
                product_name=priced.line.variant.product.name,
                variant_name=priced.line.variant.name,
                sku=priced.line.variant.sku,
                quantity=priced.line.quantity,
                unit_price=priced.unit_price,
                is_shipping_required=(
                    priced.line.variant.product.product_type.is_shipping_required
                ),
            )
            for priced in summary.lines
        ]
    )


def _create_fulfillments(
    *, order: Order, order_lines: list[OrderLine], shipping: ShippingQuote
) -> None:
    """Create a pending fulfillment per quoted shipment and reserve its stock.

    Raises:
        DeliveryUnavailableError: when no method can deliver a shipment.
    """
    lines_by_variant = {line.variant_id: line for line in order_lines}
    for shipment in shipping.shipments:
        option = shipment.option
        if option is None:
            raise DeliveryUnavailableError()
        fulfillment = Fulfillment.objects.create(
            order=order,
            supplier=shipment.supplier,
            shipping_method=option.method,
            shipping_method_name=(
                option.method.name if option.method else AGREED_DELIVERY
            ),
            carrier=option.method.carrier if option.method else "",
            agreed_min_days=None if option.method else option.min_delivery_days,
            agreed_max_days=None if option.method else option.max_delivery_days,
            shipping_price=option.price,
            shipping_cost_price=option.cost_price,
            package_count=option.package_count,
        )
        FulfillmentLine.objects.bulk_create(
            [
                FulfillmentLine(
                    fulfillment=fulfillment,
                    order_line=lines_by_variant[item.variant.pk],
                    stock=item.stock,
                    quantity=item.quantity,
                    unit_cost_price=item.stock.cost_price,
                )
                for item in shipment.items
            ]
        )
        for item in shipment.items:
            if item.variant.track_inventory:
                allocate_stock(
                    stock=item.stock,
                    quantity=item.quantity,
                    reference=f"order:{order.pk}",
                )


def _fulfillment_status(*, order: Order) -> str:
    """Derive a paid order's status from its fulfillments that are not canceled."""
    statuses = set(
        Fulfillment.objects.filter(order=order)
        .exclude(status=Fulfillment.Status.CANCELED)
        .values_list("status", flat=True)
    )
    if Fulfillment.Status.PENDING not in statuses:
        return Order.Status.FULFILLED
    if len(statuses) > 1:
        return Order.Status.PARTIALLY_FULFILLED
    return Order.Status.UNFULFILLED


def _send_order_email(*, order: Order, template: str, **context: Any) -> None:
    """Queue an orders/emails template to the order's email address."""
    send_email(
        to=order.email,
        template=f"orders/emails/{template}",
        context={"order": order, **context},
    )
