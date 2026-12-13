import uuid
from collections.abc import Mapping
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from payments.models import Customer, Payment
from payments.providers.base import (
    ChargeUpdate,
    CheckoutContents,
    CheckoutSession,
    CheckoutState,
    CheckoutUpdate,
    WebhookNotice,
    WebhookSignatureError,
)


class DummyProvider:
    """Stand-in for development without provider keys: every payment is paid.

    The payment page is the success page itself, so the customer never leaves the
    site. It refuses to load unless DEBUG is on.
    """

    name = "dummy"

    def __init__(self) -> None:
        if not settings.DEBUG:
            raise ImproperlyConfigured(
                "DummyProvider marks every order as paid; it only runs with DEBUG on."
            )

    def save_customer(self, *, customer: Customer) -> str:
        """Return the customer's id, made up on first use."""
        return customer.provider_reference or f"dummy-{uuid.uuid4()}"

    def start_checkout(
        self,
        *,
        payment: Payment,
        customer: Customer,
        contents: CheckoutContents,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutSession:
        """Return the success page as the payment page."""
        return CheckoutSession(
            reference=f"dummy-{payment.token}", url=success_url, expires_at=None
        )

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        """Report the payment as paid in full."""
        return CheckoutState(
            status=Payment.Status.PAID,
            amount=payment.amount,
            currency=payment.currency,
            payment_reference=payment.provider_reference,
        )

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        """Report the payment as paid; there is no page to close."""
        return self.get_checkout(payment=payment)

    def refund(self, *, payment: Payment) -> str:
        """Return a made-up refund id."""
        return f"dummy-refund-{payment.token}"

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> WebhookNotice:
        """Refuse every request; this provider sends no webhooks."""
        raise WebhookSignatureError("The dummy provider sends no webhooks.")

    def checkout_update(self, *, payload: Mapping[str, Any]) -> CheckoutUpdate | None:
        """Return None; there are no webhook payloads to read."""
        return None

    def charge_update(self, *, payload: Mapping[str, Any]) -> ChargeUpdate | None:
        """Return None; there are no webhook payloads to read."""
        return None

    def offered_payment_methods(self) -> frozenset[str]:
        """Return no methods; the dummy page takes no payment at all."""
        return frozenset()
