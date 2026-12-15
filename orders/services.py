import logging
from contextlib import suppress
from datetime import timedelta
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
    get_cart_summary,
    get_cart_totals,
)
from cart.services import add_to_cart, set_checkout_details
from common.emails import normalize_email
from common.money import ZERO, format_money
from common.tasks import enqueue_on_commit
from discounts.models import VoucherUse
from mailer.services import send_email
from notifications.services import notify_order_paid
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
from orders.selectors import SHIPPABLE_PAYMENT_STATUSES, abandoned_after
from shipping.selectors import ShippingQuote
from suppliers.services import allocate_stock, deallocate_stock, fulfill_stock

logger = logging.getLogger(__name__)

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


def place_order(*, cart: Cart) -> Order:
    """Turn the cart into an unpaid order and reserve its stock, in one transaction.

    Args:
        cart: Cart to order; it needs an email, its own or its user's, and a
            shipping address when a line needs shipping. It is deleted; its own
            addresses and its customer note move to the order, a user's saved
            address is copied.

    Returns:
        The order, unconfirmed and unpaid, with its lines and one pending
        fulfillment per supplier holding its delivery method and price; total is
        the subtotal less the discount plus delivery, and a discount code's use
        is recorded. A signed-in customer without a saved address gets the
        delivery address as their default.

    Raises:
        EmptyCartError: when the cart has no lines.
        CartGoneError: when the cart was already ordered.
        EmailRequiredError: when neither the cart nor its user has an email.
        VoucherNotFoundError: when the cart's discount code no longer matches an
            active voucher.
        VoucherExpiredError: when the code's voucher has ended.
        VoucherMinimumError: when the pieces cost less than the voucher's
            minimum; params carry minimum.
        VoucherUsedUpError: when the voucher's uses ran out.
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
        summary = get_cart_summary(cart=cart, lock=True)
        if not summary.lines:
            raise EmptyCartError()
        email = cart.email or (cart.user.email if cart.user else "")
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
        shipping_address = _order_address(address=cart.shipping_address)
        billing_address = (
            _order_address(address=cart.billing_address) or shipping_address
        )
        if cart.user and shipping_address:
            save_first_address(user=cart.user, address=shipping_address)
        order = Order.objects.create(
            user=cart.user,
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
            VoucherUse.objects.create(
                voucher=discount.voucher, order=order, user=cart.user
            )
        OrderEvent.objects.create(
            order=order, kind=OrderEvent.Kind.PLACED, user=cart.user
        )
        cart.delete()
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
    """Record the order's payment, email its confirmation and tell the store.

    The store's copy goes to NEW_ORDER_EMAIL, and none is sent while that setting is
    empty. The purchase is reported to analytics and the ad platforms by tasks.

    Args:
        order: Order that was paid; re-fetched and row-locked inside the call.

    Returns:
        The locked, re-fetched order, paid and unfulfilled, or fulfilled when it
        has nothing to ship.

    Raises:
        OrderCanceledError: when the order was canceled before the payment came
            in, so a person has to refund the payment; params carry order.
    """
    with transaction.atomic():
        order = _lock_order(order_id=order.pk)
        if order.payment_status == Order.PaymentStatus.PAID:
            return order
        if order.status == Order.Status.CANCELED:
            raise OrderCanceledError(order=order)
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

    An order the unpaid-order sweep cancels gets an email with a link back to
    checkout, which gives the customer their cart back once. No email goes when a
    payment of the order took money, as one a person refunded after it did not
    match the total: the email would say nothing was charged.

    Args:
        order: Order to cancel; re-fetched and row-locked inside the call.
        user: Who canceled it, stored on the event; None for the sweep.
        message: Reason stored on the event, for the people reading the timeline.
        reason: Why it was canceled, stored on the order when the code acts on
            it later; None when a person canceled it.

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
    """Cancel an unpaid order and put its pieces and details back in a cart.

    An order the unpaid-order sweep already canceled is not canceled again: its
    pieces and details come back once, for a customer who returns late.

    Args:
        order: Order to reopen; re-fetched and row-locked inside the call.

    Returns:
        The cart holding the order's email, copies of its addresses, its note,
        its discount code and its lines: the user's cart, with quantities added to
        lines already in it, or a new guest cart whose token the caller keeps in
        the session. A line whose product is no longer published or in stock is
        left out.

    Raises:
        OrderCanceledError: when the order is already canceled, other than by
            the sweep, or its cart was already given back; params carry order.
        OrderPaidError: when the order is no longer unpaid; params carry order.
        InsufficientStockError: when a stock row holds fewer reserved units than
            the order reserved on it.

    The user's cart is locked before any stock row, the order place_order locks
    them in, so the two cannot wait on each other.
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
        lines = (
            OrderLine.objects.filter(order=order)
            .select_related("variant__product__product_type")
            .order_by("pk")
        )
        for line in lines:
            if line.variant is not None:
                with suppress(ProductUnavailableError, QuantityUnavailableError):
                    add_to_cart(cart=cart, variant=line.variant, quantity=line.quantity)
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
    return cart


def mark_order_refunded(
    *, order: Order, amount: Decimal, total_refunded: Decimal
) -> Order:
    """Record money of a paid order that went back to the customer.

    A refund of the whole total makes the order refunded: its parcels that have
    not left are canceled and their stock released, and the order is canceled
    when nothing had left. A smaller total makes it partially refunded and changes
    nothing else, so it can still ship. The refund is reported to analytics.

    Args:
        order: Paid order; re-fetched and row-locked inside the call.
        amount: What this refund gave back.
        total_refunded: Everything given back on the order so far, this refund
            included.

    Returns:
        The locked, re-fetched order; unchanged when it was not paid.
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
    """Note on the order that its customer disputed the payment with their bank.

    Args:
        order: Order whose payment is disputed.
        status: The dispute's status at the provider, such as needs_response,
            won or lost.
        reason: The reason the bank gave, if any.

    Returns:
        The order, with the event added.
    """
    OrderEvent.objects.create(
        order=order,
        kind=OrderEvent.Kind.DISPUTED,
        message=" ".join(filter(None, [status, reason])),
    )
    logger.info("Order %s payment disputed: %s", order.pk, status)
    return order


def claim_guest_orders(*, user: User) -> int:
    """Give the user the orders placed as a guest with the user's email address.

    A user whose email is not confirmed claims nothing.

    Args:
        user: User to give the orders to.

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
    """Cancel every unpaid order that can no longer be paid, releasing its stock.

    An order is abandoned once its payment page has closed: it was placed longer
    ago than abandoned_after() and has no payment page still open. Past
    ORDER_UNPAID_TTL_HOURS it goes even while a page was never seen to close,
    such as when the provider could not be asked. An order whose payment is being
    processed, or brought money in, is always left alone: its money may yet
    arrive, or a person has to settle it. One that cannot be canceled is logged
    and skipped.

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
        fulfillment: Fulfillment that left; refreshed inside the call.
        carrier: Carrier name; an empty value keeps the one already stored.
        tracking_number: Tracking number; an empty value keeps the stored one.
        tracking_url: Carrier page following the parcels; an empty value keeps
            the stored one.
        user: Staff member who recorded it, stored on the event.

    Returns:
        The fulfillment, shipped; its order becomes partially fulfilled or
        fulfilled.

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
        for line in lines:
            if line.stock.variant.track_inventory:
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
        fulfillment: Fulfillment that arrived; refreshed inside the call.
        user: Staff member who recorded it, stored on the event.

    Returns:
        The fulfillment, delivered.

    Raises:
        FulfillmentNotShippedError: when it is not shipped, or already delivered;
            params carry fulfillment.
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


def _lock_cart(*, cart_id: int) -> Cart:
    """Return the cart re-fetched and row-locked; CartGoneError when it is gone."""
    cart = Cart.objects.select_for_update().filter(pk=cart_id).first()
    if cart is None:
        raise CartGoneError()
    return cart


def _lock_order(*, order_id: int) -> Order:
    """Return the order re-fetched and row-locked until commit."""
    return Order.objects.select_for_update().get(pk=order_id)


def _order_address(*, address: Address | None) -> Address | None:
    """Return the cart's own address row as is, or a copy of a user's saved one."""
    if address is None or address.user_id is None:
        return address
    return copy_address(address=address)


def _cancel_order(
    *,
    order: Order,
    user: User | None,
    message: str,
    reason: Order.CancelReason | None = None,
) -> None:
    """Cancel the locked unpaid order and fulfillments; free its stock and voucher."""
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
    """Cancel the locked order's fulfillments that have not left; free their stock."""
    lines = (
        FulfillmentLine.objects.filter(
            fulfillment__order=order, fulfillment__status=Fulfillment.Status.PENDING
        )
        .select_related("stock__variant")
        .order_by("stock_id")
    )
    for line in lines:
        if line.stock.variant.track_inventory:
            deallocate_stock(
                stock=line.stock,
                quantity=line.quantity,
                reference=f"order:{order.pk}",
            )
    Fulfillment.objects.filter(order=order, status=Fulfillment.Status.PENDING).update(
        status=Fulfillment.Status.CANCELED, last_updated_at=timezone.now()
    )


def _is_restorable(*, order: Order) -> bool:
    """Tell whether the sweep canceled the order and its cart was not given back."""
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
    """Write one order line per cart line, copying names, sku and current price."""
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
    """Write a pending fulfillment per quoted shipment and reserve its stock.

    Raises:
        DeliveryUnavailableError: when a shipment has no method to deliver it.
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
            shipping_method_name=option.method.name,
            carrier=option.method.carrier,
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
    """Return the status a paid order has, judged by its uncanceled fulfillments."""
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
    """Queue one of the orders/emails templates to the order's email address."""
    send_email(
        to=order.email,
        template=f"orders/emails/{template}",
        context={"order": order, **context},
    )
