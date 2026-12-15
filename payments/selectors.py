from dataclasses import dataclass
from enum import StrEnum

from orders.models import Order
from payments.models import Payment
from payments.providers import get_payment_provider

PROMISED_PAYMENT_METHODS = ("card", "apple_pay", "google_pay")
DELAYED_PAYMENT_METHODS = frozenset(
    {
        "acss_debit",
        "au_becs_debit",
        "bacs_debit",
        "boleto",
        "customer_balance",
        "konbini",
        "multibanco",
        "oxxo",
        "sepa_debit",
        "sofort",
        "us_bank_account",
    }
)


@dataclass(frozen=True, slots=True)
class PaymentMethodCheck:
    """Payment methods the hosted page offers, compared with the store's requirements.

    missing lists promised methods that are not offered; delayed lists offered methods
    whose funds arrive days later.
    """

    offered: tuple[str, ...]
    missing: tuple[str, ...]
    delayed: tuple[str, ...]

    @property
    def is_ready(self) -> bool:
        """Whether no method is missing or delayed."""
        return not self.missing and not self.delayed


def get_payment_method_check() -> PaymentMethodCheck:
    """Fetch the methods the provider's page offers and check them.

    Card, Apple Pay and Google Pay are required because the checkout, help and legal
    pages promise them. Delayed methods are flagged because their funds arrive after
    the unpaid-order sweep cancels the order.

    Raises:
        PaymentProviderError: when the provider refuses or cannot be reached.
    """
    offered = get_payment_provider().offered_payment_methods()
    return PaymentMethodCheck(
        offered=tuple(sorted(offered)),
        missing=tuple(name for name in PROMISED_PAYMENT_METHODS if name not in offered),
        delayed=tuple(sorted(offered & DELAYED_PAYMENT_METHODS)),
    )


class PaymentState(StrEnum):
    """Customer-facing payment state of an order."""

    CONFIRMED = "confirmed"
    REFUNDED = "refunded"
    MISMATCH = "mismatch"
    CONFIRMING = "confirming"


REFUND_STATUSES = (Payment.Status.REFUNDED, Payment.Status.PARTIALLY_REFUNDED)
CONFIRMED_ORDER_STATUSES = (
    Order.PaymentStatus.PAID,
    Order.PaymentStatus.PARTIALLY_REFUNDED,
)


def get_latest_payment(*, order: Order) -> Payment | None:
    """Return the order's most recently created payment, if any."""
    return Payment.objects.filter(order=order).order_by("-pk").first()


def get_order_payment_state(*, order: Order) -> PaymentState:
    """Return the customer-facing payment state of an order.

    Args:
        order: Order with its current payment_status.

    Returns:
        CONFIRMED when paid or partially refunded; REFUNDED when the order is
        refunded or its latest payment was refunded, even partially; MISMATCH when
        the latest payment's amount differs from the total and needs manual
        settlement; otherwise CONFIRMING.
    """
    if order.payment_status in CONFIRMED_ORDER_STATUSES:
        return PaymentState.CONFIRMED
    if order.payment_status == Order.PaymentStatus.REFUNDED:
        return PaymentState.REFUNDED
    latest = get_latest_payment(order=order)
    if latest is not None and latest.status in REFUND_STATUSES:
        return PaymentState.REFUNDED
    if latest is not None and latest.status == Payment.Status.PARTIALLY_PAID:
        return PaymentState.MISMATCH
    return PaymentState.CONFIRMING
