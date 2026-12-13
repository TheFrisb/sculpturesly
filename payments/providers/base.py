from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from common.money import ZERO
from payments.models import Customer, Payment


class PaymentProviderError(Exception):
    """A provider refused a request or could not be reached."""


class WebhookSignatureError(Exception):
    """A webhook request was not signed by the provider or could not be read."""


@dataclass(frozen=True, slots=True)
class CheckoutItem:
    """One line of the payment page: what is paid for, its unit price and count."""

    name: str
    unit_amount: Decimal
    quantity: int


@dataclass(frozen=True, slots=True)
class CheckoutDiscount:
    """A discount the payment page takes off the items, shown with its code."""

    code: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class CheckoutContents:
    """What the payment page lists: the items, delivery apart, and a discount.

    The discount comes off the items only, never off delivery.
    """

    items: list[CheckoutItem]
    delivery: CheckoutItem | None = None
    discount: CheckoutDiscount | None = None

    @property
    def total(self) -> Decimal:
        """What the page charges: the items, less the discount, plus delivery."""
        items = sum((item.unit_amount * item.quantity for item in self.items), ZERO)
        delivery = self.delivery.unit_amount if self.delivery else ZERO
        discount = self.discount.amount if self.discount else ZERO
        return items - discount + delivery


@dataclass(frozen=True, slots=True)
class CheckoutSession:
    """A payment page the provider opened: its id, its address and when it closes."""

    reference: str
    url: str
    expires_at: datetime | None


@dataclass(frozen=True, slots=True)
class CheckoutState:
    """Where a payment page stands, as a Payment.Status.

    amount and currency are what the customer paid, and payment_reference is the
    provider's id of that charge; all three are set only for a paid page.
    """

    status: str
    amount: Decimal = ZERO
    currency: str = ""
    payment_reference: str = ""


@dataclass(frozen=True, slots=True)
class WebhookNotice:
    """A verified webhook: the provider's event id and type with its full payload."""

    event_id: str
    event_type: str
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CheckoutUpdate:
    """The payment page a webhook is about and the state it reports."""

    reference: str
    state: CheckoutState


@dataclass(frozen=True, slots=True)
class ChargeUpdate:
    """What a webhook reports about a charge after its payment page was paid.

    payment_reference is the provider's id of the charge, as
    CheckoutState.payment_reference gave it. For a refund, refunded_share is the
    part of the charge given back so far, from 0 to 1, so it holds whatever
    currency the customer paid in. For a dispute, dispute is its status at the
    provider, such as needs_response, won or lost, and dispute_reason the reason
    the bank gave.
    """

    payment_reference: str
    refunded_share: Decimal | None = None
    dispute: str = ""
    dispute_reason: str = ""


class PaymentProvider(Protocol):
    """Payment provider contract; get_payment_provider builds it with no arguments.

    Every method that talks to the provider raises PaymentProviderError when the
    provider refuses or cannot be reached, so call them outside transactions.
    """

    name: str

    def save_customer(self, *, customer: Customer) -> str:
        """Create the customer at the provider, or update the one it already has.

        Args:
            customer: Customer whose email and user are sent; an empty
                provider_reference means it does not exist there yet.

        Returns:
            The provider's id for the customer.
        """
        ...

    def start_checkout(
        self,
        *,
        payment: Payment,
        customer: Customer,
        contents: CheckoutContents,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutSession:
        """Open a hosted payment page for the payment.

        Args:
            payment: Pending payment, with its order loaded; its currency prices
                the contents.
            customer: Customer that pays, already saved at the provider.
            contents: What the page lists; its total is the payment's amount.
            success_url: Where the customer lands after paying.
            cancel_url: Where a customer who backs out lands.
        """
        ...

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        """Return where the payment's page stands right now."""
        ...

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        """Close the payment's page so it can no longer be paid.

        Returns:
            The state after closing; a page the customer already completed keeps
            its paid or processing state instead of raising.
        """
        ...

    def refund(self, *, payment: Payment) -> str:
        """Give a paid payment's full amount back; return the provider's refund id.

        Repeating the call for one payment refunds once.
        """
        ...

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> WebhookNotice:
        """Check a webhook request's signature and read its event.

        Args:
            payload: Raw request body, exactly as received.
            headers: Request headers, which carry the signature.

        Raises:
            WebhookSignatureError: when the signature is missing or wrong, or the
                body is not an event.
        """
        ...

    def checkout_update(self, *, payload: Mapping[str, Any]) -> CheckoutUpdate | None:
        """Read a stored webhook payload; None when it is not about a payment page."""
        ...

    def charge_update(self, *, payload: Mapping[str, Any]) -> ChargeUpdate | None:
        """Read a stored webhook payload about a refund or a dispute; else None."""
        ...

    def offered_payment_methods(self) -> frozenset[str]:
        """Return the payment methods the hosted page offers, by Stripe's type names.

        Names are such as card, apple_pay or sepa_debit; a method is offered when
        the account may take it and it is switched on.
        """
        ...
