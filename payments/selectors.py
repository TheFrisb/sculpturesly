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
    """The methods the payment page offers, set against what the shop needs.

    offered is every method on the page; missing are the promised ones it lacks;
    delayed are offered ones whose money arrives days later.
    """

    offered: tuple[str, ...]
    missing: tuple[str, ...]
    delayed: tuple[str, ...]

    @property
    def is_ready(self) -> bool:
        """Tell whether nothing is missing and nothing is delayed."""
        return not self.missing and not self.delayed


def get_payment_method_check() -> PaymentMethodCheck:
    """Ask the payment provider which methods its page offers and check them.

    The checkout, help and legal pages promise card, Apple Pay and Google Pay. A
    delayed method's money comes after the unpaid-order sweep cancels the order.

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
    """What a customer is told about the money of an order they placed."""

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
    """Return the payment the order's customer was last sent to, if any.

    Args:
        order: Order whose payments to look at.
    """
    return Payment.objects.filter(order=order).order_by("-pk").first()


def get_order_payment_state(*, order: Order) -> PaymentState:
    """Return where the money of an order stands, for the customer's pages.

    Args:
        order: Order with its current payment_status.

    Returns:
        CONFIRMED once paid, a partial refund included; REFUNDED when the money
        went back; MISMATCH when its latest payment brought a sum other than the
        total, for a person to settle; else CONFIRMING, while the payment is
        awaited.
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
