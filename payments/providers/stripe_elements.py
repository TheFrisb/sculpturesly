import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import stripe
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from stripe.params import PaymentIntentCreateParams

from common.money import from_minor_units, to_minor_units
from payments.models import Customer, Payment
from payments.providers.base import (
    INVALID_CONFIRMATION_REASON,
    CheckoutSession,
    CheckoutState,
    CheckoutUpdate,
    PaymentForm,
    PaymentProviderError,
    PaymentRefusedError,
)
from payments.providers.stripe import StripeProvider, _provider_errors

logger = logging.getLogger(__name__)

STRIPE_JS = "https://js.stripe.com/endive/stripe.js"
INTEGRATION = "elements"
INTENT_PREFIX = "pi_"
INTENT_EVENT_PREFIX = "payment_intent."
INTENT_FAILED_EVENT = "payment_intent.payment_failed"
PUBLISHABLE_KEY_PREFIX = "pk_"
CARD_ERROR = "card_error"
WALLETS = frozenset({"apple_pay", "google_pay"})
REFUSED_REASON = "payment_refused"
REFUSED_MESSAGE = "Your payment method was refused."
TOKEN_PARAMETER = "confirmation_token"
TOKEN_REASON = INVALID_CONFIRMATION_REASON
TOKEN_MESSAGE = "We couldn't use those payment details. Enter them again."
UNFINISHED_STATUSES = ("requires_payment_method", "requires_confirmation")


class StripeElementsProvider(StripeProvider):
    """Stripe's Payment Element on the store's own page, confirmed from the server.

    A payment is a PaymentIntent. The Checkout Sessions that StripeProvider opened
    before a switch to this provider are still read, closed and reported, under the
    same provider name, customers and webhook endpoint.
    """

    def __init__(self) -> None:
        super().__init__()
        if not settings.STRIPE_PUBLISHABLE_KEY.startswith(PUBLISHABLE_KEY_PREFIX):
            raise ImproperlyConfigured(
                "StripeElementsProvider needs STRIPE_PUBLISHABLE_KEY for its form, "
                "a key that starts with pk_."
            )

    def payment_form(self) -> PaymentForm:
        """Return Stripe.js and the publishable key the Payment Element needs."""
        return PaymentForm(
            script=STRIPE_JS, publishable_key=settings.STRIPE_PUBLISHABLE_KEY
        )

    def open_checkout(self, *, payment: Payment, customer: Customer) -> CheckoutSession:
        """Create an unconfirmed PaymentIntent for the payment's amount.

        Nothing is charged yet. The intent's id is returned first so that it is stored
        before the charge, and a webhook about the charge always finds its payment.
        """
        order = payment.order
        references = {
            "order": str(order.token),
            "payment": str(payment.token),
            "integration": INTEGRATION,
        }
        params: PaymentIntentCreateParams = {
            "amount": to_minor_units(payment.amount),
            "currency": payment.currency.lower(),
            "customer": customer.provider_reference,
            "description": f"Order {order}",
            "metadata": references,
            "automatic_payment_methods": {"enabled": True},
        }
        address = order.shipping_address
        if address is not None:
            params["shipping"] = {
                "name": f"{address.first_name} {address.last_name}".strip(),
                "phone": address.phone,
                "address": {
                    "line1": address.street_address_1,
                    "line2": address.street_address_2,
                    "city": address.city,
                    "postal_code": address.postal_code,
                    "country": address.country,
                },
            }
        with _provider_errors():
            intent = self._api.v1.payment_intents.create(
                params, {"idempotency_key": f"payment-{payment.token}"}
            )
        return CheckoutSession(
            reference=intent.id,
            url="",
            expires_at=timezone.now()
            + timedelta(minutes=settings.PAYMENT_CHECKOUT_TTL_MINUTES),
        )

    def confirm_checkout(
        self, *, payment: Payment, confirmation: str, return_url: str
    ) -> CheckoutSession:
        """Confirm the payment's PaymentIntent with a ConfirmationToken.

        Raises:
            PaymentRefusedError: when the card or payment method was refused, or
                the token is unknown, used or expired; the intent is canceled.
            PaymentProviderError: when Stripe refuses for another reason or cannot
                be reached; the intent may be open or even paid, so the caller
                must close it to learn which.
        """
        reference = payment.provider_reference
        try:
            intent = self._api.v1.payment_intents.confirm(
                reference,
                {"confirmation_token": confirmation, "return_url": return_url},
                {"idempotency_key": f"confirm-{payment.token}"},
            ).to_dict()
        except stripe.CardError as exc:
            self._cancel(payment=payment)
            raise PaymentRefusedError(
                reason=_refusal_code(error=exc),
                customer_message=exc.user_message or REFUSED_MESSAGE,
            ) from exc
        except stripe.InvalidRequestError as exc:
            if exc.param != TOKEN_PARAMETER:
                raise PaymentProviderError(str(exc)) from exc
            self._cancel(payment=payment)
            raise PaymentRefusedError(
                reason=TOKEN_REASON, customer_message=TOKEN_MESSAGE
            ) from exc
        except stripe.StripeError as exc:
            raise PaymentProviderError(str(exc)) from exc
        if intent["status"] == "requires_action":
            return CheckoutSession(
                reference=reference,
                url="",
                expires_at=payment.expires_at,
                client_secret=intent["client_secret"],
            )
        if intent["status"] in UNFINISHED_STATUSES:
            self._cancel(payment=payment)
            error = intent.get("last_payment_error") or {}
            is_card_error = error.get("type") == CARD_ERROR
            raise PaymentRefusedError(
                reason=_error_reason(error=error),
                customer_message=(error.get("message") if is_card_error else "")
                or REFUSED_MESSAGE,
            )
        return CheckoutSession(
            reference=reference,
            url="",
            expires_at=payment.expires_at,
            state=_intent_state(intent=intent),
        )

    def resume_checkout(self, *, payment: Payment) -> CheckoutSession:
        """Read the payment's PaymentIntent without canceling it.

        Returns:
            Its state, and its client secret while Stripe waits for the customer
            to approve the payment with their bank. A hosted Checkout Session is
            returned with its state alone.
        """
        reference = payment.provider_reference
        if not _is_intent(reference=reference):
            return CheckoutSession(
                reference=reference,
                url="",
                expires_at=payment.expires_at,
                state=super().get_checkout(payment=payment),
            )
        with _provider_errors():
            intent = self._api.v1.payment_intents.retrieve(reference).to_dict()
        is_waiting = intent["status"] == "requires_action"
        return CheckoutSession(
            reference=reference,
            url="",
            expires_at=payment.expires_at,
            client_secret=intent["client_secret"] if is_waiting else "",
            state=_intent_state(intent=intent),
        )

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        """Return the state of the payment's PaymentIntent or Checkout Session.

        A PaymentIntent never expires at Stripe. One whose attempt failed, or that is
        still unpaid after the payment's expires_at, is canceled here and returned as
        canceled.
        """
        if not _is_intent(reference=payment.provider_reference):
            return super().get_checkout(payment=payment)
        with _provider_errors():
            intent = self._api.v1.payment_intents.retrieve(
                payment.provider_reference
            ).to_dict()
        state = _intent_state(intent=intent)
        if state.status == Payment.Status.PENDING and _is_over(
            payment=payment, intent=intent
        ):
            return self.expire_checkout(payment=payment)
        return state

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        """Cancel the PaymentIntent; return its current state if Stripe refuses."""
        reference = payment.provider_reference
        if not _is_intent(reference=reference):
            return super().expire_checkout(payment=payment)
        try:
            intent = self._api.v1.payment_intents.cancel(reference)
        except stripe.InvalidRequestError:
            with _provider_errors():
                intent = self._api.v1.payment_intents.retrieve(reference)
        except stripe.StripeError as exc:
            raise PaymentProviderError(str(exc)) from exc
        return _intent_state(intent=intent.to_dict())

    def checkout_update(self, *, payload: Mapping[str, Any]) -> CheckoutUpdate | None:
        """Parse a payment_intent event of this integration, or a session event.

        The intents behind hosted Checkout Sessions send the same events; those are
        left to the session's own events. A payment_failed event is a refusal, in
        the browser or at the bank, and carries its reason.
        """
        if not payload["type"].startswith(INTENT_EVENT_PREFIX):
            return super().checkout_update(payload=payload)
        intent = payload["data"]["object"]
        if (intent.get("metadata") or {}).get("integration") != INTEGRATION:
            return None
        if payload["type"] == INTENT_FAILED_EVENT:
            return CheckoutUpdate(
                reference=intent["id"],
                state=CheckoutState(
                    status=Payment.Status.FAILED,
                    reason=_error_reason(error=intent.get("last_payment_error") or {}),
                ),
            )
        return CheckoutUpdate(
            reference=intent["id"], state=_intent_state(intent=intent)
        )

    def offered_payment_methods(self) -> frozenset[str]:
        """Return the methods the form offers on the store's domain.

        Apple Pay and Google Pay show in Elements only on a domain registered with
        Stripe, so each is left out unless SITE_URL's domain is active for it.
        """
        offered = super().offered_payment_methods()
        wallets = offered & WALLETS
        if not wallets:
            return offered
        with _provider_errors():
            domains = self._api.v1.payment_method_domains.list(
                {
                    "domain_name": urlsplit(settings.SITE_URL).hostname or "",
                    "enabled": True,
                    "limit": 1,
                }
            )
        domain = domains.data[0].to_dict() if domains.data else {}
        active = {
            name
            for name in wallets
            if (domain.get(name) or {}).get("status") == "active"
        }
        return offered - (wallets - active)

    def _cancel(self, *, payment: Payment) -> None:
        """Cancel a PaymentIntent whose attempt failed; a refusal is only logged."""
        try:
            self._api.v1.payment_intents.cancel(payment.provider_reference)
        except stripe.StripeError as exc:
            logger.warning(
                "Could not cancel refused payment %s: %s", payment.token, exc
            )


def _is_intent(*, reference: str) -> bool:
    """Return whether a provider reference is a PaymentIntent's id."""
    return reference.startswith(INTENT_PREFIX)


def _is_over(*, payment: Payment, intent: Mapping[str, Any]) -> bool:
    """Return whether an unpaid intent's attempt failed or its time ran out."""
    has_failed = intent["status"] == "requires_payment_method" and bool(
        intent.get("last_payment_error")
    )
    is_late = payment.expires_at is not None and payment.expires_at < timezone.now()
    return has_failed or is_late


def _refusal_code(*, error: stripe.CardError) -> str:
    """Return the bank's decline code, or Stripe's error code without one."""
    detail = error.error
    return (detail.decline_code if detail else "") or error.code or REFUSED_REASON


def _error_reason(*, error: Mapping[str, Any]) -> str:
    """Return the refusal code of an intent's last_payment_error."""
    return error.get("decline_code") or error.get("code") or REFUSED_REASON


def _intent_state(*, intent: Mapping[str, Any]) -> CheckoutState:
    """Convert a PaymentIntent, from the API or a webhook, into a CheckoutState."""
    if intent["status"] == "succeeded":
        return CheckoutState(
            status=Payment.Status.PAID,
            amount=from_minor_units(intent["amount_received"]),
            currency=intent["currency"].upper(),
            payment_reference=intent["id"],
        )
    if intent["status"] == "processing":
        return CheckoutState(status=Payment.Status.PROCESSING)
    if intent["status"] == "canceled":
        return CheckoutState(status=Payment.Status.CANCELED)
    return CheckoutState(status=Payment.Status.PENDING)
