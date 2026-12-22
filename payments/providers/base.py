from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

from common.money import ZERO
from payments.models import Customer, Payment

INVALID_CONFIRMATION_REASON = "confirmation_token_invalid"

_customer_waiting: ContextVar[bool] = ContextVar(
    "payments_customer_waiting", default=False
)


@contextmanager
def customer_waiting() -> Generator[None]:
    """Mark the provider calls made inside as holding up a customer's request.

    A provider gives such calls a short time limit and does not repeat them, so the
    request answers before the web server gives up on it. Calls made outside, by the
    sweeps and the webhook tasks, keep the provider's longer limits and retries.
    """
    token = _customer_waiting.set(True)
    try:
        yield
    finally:
        _customer_waiting.reset(token)


def is_customer_waiting() -> bool:
    """Return whether the current call runs inside customer_waiting."""
    return _customer_waiting.get()


class PaymentProviderError(Exception):
    """A provider refused a request or could not be reached."""


class MissingReferenceError(PaymentProviderError):
    """The provider has no object with an id the store sent, such as a customer."""


class PaymentRefusedError(PaymentProviderError):
    """The customer's bank or the provider refused the payment method.

    Attributes:
        reason: The provider's refusal code, such as card_declined.
        customer_message: The provider's wording for the customer.
    """

    def __init__(self, *, reason: str, customer_message: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.customer_message = customer_message


class WebhookSignatureError(Exception):
    """A webhook request has an invalid signature or an unreadable body."""


@dataclass(frozen=True, slots=True)
class CheckoutItem:
    """One line of the payment page.

    description is shown under the name, image_url is the absolute URL of its photo
    and sku the store's code for it; each is empty when the line has none.
    """

    name: str
    unit_amount: Decimal
    quantity: int
    description: str = ""
    image_url: str = ""
    sku: str = ""


@dataclass(frozen=True, slots=True)
class CheckoutDiscount:
    """A discount on the payment page's items, displayed with its code."""

    code: str
    amount: Decimal


@dataclass(frozen=True, slots=True)
class CheckoutContents:
    """Contents of the payment page: items, delivery and discount.

    The discount applies to the items only, never to delivery. min_delivery_days and
    max_delivery_days are the arrival window of the delivery in working days from the
    payment, handling included; None when unknown.
    """

    items: list[CheckoutItem]
    delivery: CheckoutItem | None = None
    discount: CheckoutDiscount | None = None
    min_delivery_days: int | None = None
    max_delivery_days: int | None = None

    @property
    def total(self) -> Decimal:
        """Amount charged: the items, less the discount, plus delivery."""
        items = sum((item.unit_amount * item.quantity for item in self.items), ZERO)
        delivery = self.delivery.unit_amount if self.delivery else ZERO
        discount = self.discount.amount if self.discount else ZERO
        return items - discount + delivery


@dataclass(frozen=True, slots=True)
class CheckoutState:
    """State of a payment page, as a Payment.Status.

    For a paid page, amount and currency are what was paid and payment_reference is the
    provider's id of the charge. For a refund, amount is the cumulative amount refunded.
    Otherwise all three are empty. reason is the provider's refusal code when the
    customer's payment method was refused, such as card_declined.
    """

    status: str
    amount: Decimal = ZERO
    currency: str = ""
    payment_reference: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class CheckoutSession:
    """A payment opened at the provider: its id, URL and expiry.

    A hosted page has a url. A payment confirmed from the store's own page has none:
    state is its outcome when the provider gave one at once, and client_secret is set
    when the customer must still approve it in the browser.
    """

    reference: str
    url: str
    expires_at: datetime | None
    client_secret: str = ""
    state: CheckoutState | None = None


@dataclass(frozen=True, slots=True)
class PaymentForm:
    """What the store's page needs to show the provider's payment form.

    script is the URL of the provider's browser library and publishable_key the key
    it is started with.
    """

    script: str
    publishable_key: str


@dataclass(frozen=True, slots=True)
class WebhookNotice:
    """A verified webhook event with its full payload."""

    event_id: str
    event_type: str
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CheckoutUpdate:
    """State of a payment page as reported by a webhook."""

    reference: str
    state: CheckoutState


@dataclass(frozen=True, slots=True)
class ChargeUpdate:
    """A refund or dispute reported by a webhook for a paid charge.

    payment_reference matches CheckoutState.payment_reference. refunded_share is the
    cumulative refunded part of the charge, from 0 to 1, which makes it independent of
    the currency paid in; None for a dispute. dispute is the dispute's status at the
    provider, such as needs_response, won or lost, and dispute_reason the bank's reason.
    refund_failure is the provider's reason when a refund it reported earlier did not
    reach the customer, and refund_reference the provider's id of that refund.
    """

    payment_reference: str
    refunded_share: Decimal | None = None
    dispute: str = ""
    dispute_reason: str = ""
    refund_failure: str = ""
    refund_reference: str = ""


class PaymentProvider(Protocol):
    """Payment provider contract; get_payment_provider calls it with no arguments.

    Methods that call the provider raise PaymentProviderError when it refuses or cannot
    be reached; call them outside transactions. Refunds are deliberately not part of the
    contract: they are made manually at the provider and reported by its webhooks.
    """

    name: str

    def save_customer(self, *, customer: Customer) -> str:
        """Create the customer at the provider, or update the existing one.

        Args:
            customer: Its email and user are sent; an empty provider_reference means it
                does not exist at the provider yet.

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
            payment: Pending payment with its order loaded; its currency applies to
                the contents.
            customer: Customer already saved at the provider.
            contents: Page contents; their total must equal the payment's amount.
            success_url: Redirect target after payment.
            cancel_url: Redirect target when the customer cancels.
        """
        ...

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        """Return the current state of the payment's page."""
        ...

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        """Close the payment's page so it can no longer be paid.

        Returns:
            The state after closing; an already completed page returns its paid or
            processing state instead of raising.
        """
        ...

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> WebhookNotice:
        """Verify a webhook request's signature and parse its event.

        Args:
            payload: Raw request body, exactly as received.
            headers: Request headers, which carry the signature.

        Raises:
            WebhookSignatureError: when the signature is missing or wrong, or the
                body is not an event.
        """
        ...

    def checkout_update(self, *, payload: Mapping[str, Any]) -> CheckoutUpdate | None:
        """Parse a stored payload about a payment page; None for other events."""
        ...

    def charge_update(self, *, payload: Mapping[str, Any]) -> ChargeUpdate | None:
        """Parse a stored payload about a refund or dispute; None for other events."""
        ...

    def offered_payment_methods(self) -> frozenset[str]:
        """Return the methods a customer can pay with, as Stripe type names.

        A method, such as card, apple_pay or sepa_debit, is offered when it is
        switched on and the account is eligible for it.
        """
        ...


@runtime_checkable
class OnPagePaymentProvider(PaymentProvider, Protocol):
    """A provider whose payment form sits on the store's own page.

    The browser collects the payment details in the provider's form and sends back a
    confirmation token. open_checkout creates the payment and confirm_checkout charges
    it with the token.
    """

    def payment_form(self) -> PaymentForm:
        """Return what the page needs to show the form."""
        ...

    def open_checkout(self, *, payment: Payment, customer: Customer) -> CheckoutSession:
        """Open the payment at the provider without charging it.

        Args:
            payment: Pending payment with its order loaded; its amount and currency
                are what will be charged.
            customer: Customer already saved at the provider.

        Returns:
            The payment's reference and expiry. The caller stores them before
            confirming, so a webhook about the charge finds the payment.
        """
        ...

    def confirm_checkout(
        self, *, payment: Payment, confirmation: str, return_url: str
    ) -> CheckoutSession:
        """Charge an opened payment with the details behind a confirmation token.

        Args:
            payment: Payment whose provider_reference open_checkout returned.
            confirmation: The token the provider's form gave the browser.
            return_url: Where the customer's bank sends them back to.

        Returns:
            The payment with its state when it is paid or processing, or its
            client_secret when the customer must approve it in the browser.

        Raises:
            PaymentRefusedError: when the payment method was refused; the payment
                is closed at the provider.
            PaymentProviderError: when the provider refuses for another reason or
                cannot be reached; the payment may still be open.
        """
        ...


@runtime_checkable
class ResumablePaymentProvider(OnPagePaymentProvider, Protocol):
    """An on-page provider whose unfinished approval the browser can take up again."""

    def resume_checkout(self, *, payment: Payment) -> CheckoutSession:
        """Read an opened payment without closing it.

        Args:
            payment: Payment whose provider_reference open_checkout returned.

        Returns:
            The payment with its current state, and its client_secret while it
            waits for the customer's approval in the browser.
        """
        ...
