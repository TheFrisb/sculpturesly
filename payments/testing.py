from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from payments.models import Customer, Payment
from payments.providers.base import (
    CheckoutSession,
    CheckoutState,
    CheckoutUpdate,
    PaymentForm,
)

TEN = Decimal("10.00")


def paid_state(*, amount: Decimal = TEN) -> CheckoutState:
    """Return the state of a payment that brought in amount euros."""
    return CheckoutState(
        status=Payment.Status.PAID,
        amount=amount,
        currency="EUR",
        payment_reference="pi_1",
    )


class FakeOnPageProvider:
    """On-page payment provider that answers what a test sets and records the calls.

    An exception set as an answer is raised.
    """

    name = "stripe"

    def __init__(self) -> None:
        self.confirmed: CheckoutSession | Exception = CheckoutSession(
            reference="pi_1", url="", expires_at=None, state=paid_state()
        )
        self.opened: CheckoutSession | Exception = CheckoutSession(
            reference="pi_1",
            url="",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.closed: CheckoutState | Exception = CheckoutState(
            status=Payment.Status.CANCELED
        )
        self.resumed: CheckoutSession | Exception = CheckoutSession(
            reference="pi_1",
            url="",
            expires_at=None,
            client_secret="pi_1_secret_x",
            state=CheckoutState(status=Payment.Status.PENDING),
        )
        self.calls: list[str] = []
        self.customers = 0
        self.intents = 0

    def payment_form(self) -> PaymentForm:
        return PaymentForm(script="https://js.example/pay.js", publishable_key="pk")

    def save_customer(self, *, customer: Customer) -> str:
        self.customers += 1
        return f"cus_{self.customers}"

    def start_checkout(self, **kwargs: Any) -> CheckoutSession:
        raise AssertionError("The hosted page must not be opened.")

    def open_checkout(self, *, payment: Payment, customer: Customer) -> CheckoutSession:
        self.calls.append("open")
        self.intents += 1
        return replace(_result(self.opened), reference=f"pi_{self.intents}")

    def confirm_checkout(
        self, *, payment: Payment, confirmation: str, return_url: str
    ) -> CheckoutSession:
        self.calls.append(f"confirm:{payment.provider_reference}:{confirmation}")
        return _result(self.confirmed)

    def resume_checkout(self, *, payment: Payment) -> CheckoutSession:
        self.calls.append("resume")
        return _result(self.resumed)

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        self.calls.append("get")
        return _result(self.closed)

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        self.calls.append("expire")
        return _result(self.closed)

    def parse_webhook(self, **kwargs: Any) -> None:
        raise AssertionError

    def checkout_update(self, *, payload: Any) -> CheckoutUpdate | None:
        return CheckoutUpdate(reference="pi_1", state=paid_state())

    def charge_update(self, *, payload: Any) -> None:
        return None

    def offered_payment_methods(self) -> frozenset[str]:
        return frozenset({"card"})


def _result(value: Any) -> Any:
    if isinstance(value, Exception):
        raise value
    return value
