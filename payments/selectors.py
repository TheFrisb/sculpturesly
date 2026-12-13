from dataclasses import dataclass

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
