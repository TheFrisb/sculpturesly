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
    """Development provider that reports every payment as paid in full.

    Uses the success page as the payment page. Raises ImproperlyConfigured unless DEBUG
    is on.
    """

    name = "dummy"

    def __init__(self) -> None:
        if not settings.DEBUG:
            raise ImproperlyConfigured(
                "DummyProvider marks every order as paid; it only runs with DEBUG on."
            )

    def save_customer(self, *, customer: Customer) -> str:
        """Return the customer's reference, generating one if it is empty."""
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
        """Return a session whose URL is the success page."""
        return CheckoutSession(
            reference=f"dummy-{payment.token}", url=success_url, expires_at=None
        )

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        """Return the payment as paid in full."""
        return CheckoutState(
            status=Payment.Status.PAID,
            amount=payment.amount,
            currency=payment.currency,
            payment_reference=payment.provider_reference,
        )

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        """Return the payment as paid in full; there is no page to close."""
        return self.get_checkout(payment=payment)

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> WebhookNotice:
        """Raise WebhookSignatureError; this provider sends no webhooks."""
        raise WebhookSignatureError("The dummy provider sends no webhooks.")

    def checkout_update(self, *, payload: Mapping[str, Any]) -> CheckoutUpdate | None:
        """Return None; this provider sends no webhooks."""
        return None

    def charge_update(self, *, payload: Mapping[str, Any]) -> ChargeUpdate | None:
        """Return None; this provider sends no webhooks."""
        return None

    def offered_payment_methods(self) -> frozenset[str]:
        """Return an empty set; this provider has no payment methods."""
        return frozenset()
