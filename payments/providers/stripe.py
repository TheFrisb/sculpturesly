import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any

import stripe
from django.conf import settings
from django.utils import timezone
from stripe.params.checkout import SessionCreateParams

from common.money import from_minor_units, to_minor_units
from payments.models import Customer, Payment
from payments.providers.base import (
    ChargeUpdate,
    CheckoutContents,
    CheckoutSession,
    CheckoutState,
    CheckoutUpdate,
    PaymentProviderError,
    WebhookNotice,
    WebhookSignatureError,
)

CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 15
INTEGRATION_IDENTIFIER = "hosted_checkout_qmxtrvbz"
SIGNATURE_HEADER = "Stripe-Signature"
CHECKOUT_EVENT_PREFIX = "checkout.session."
PAYMENT_FAILED_EVENT = "checkout.session.async_payment_failed"
CHARGE_REFUNDED_EVENT = "charge.refunded"
DISPUTE_EVENTS = ("charge.dispute.created", "charge.dispute.closed")
COUPON_NAME_LENGTH = 40
CONFIGURATION_PAGE_SIZE = 100


class StripeProvider:
    """Stripe's hosted Checkout page.

    The payment methods offered are the ones switched on in the Stripe Dashboard.
    """

    name = "stripe"

    def __init__(self) -> None:
        self._client = stripe.StripeClient(
            settings.STRIPE_SECRET_KEY,
            max_network_retries=1,
            http_client=stripe.RequestsClient(
                timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS)
            ),
        )

    def save_customer(self, *, customer: Customer) -> str:
        """Create or update the Stripe Customer; return its id."""
        metadata = {"user_id": str(customer.user_id)} if customer.user_id else {}
        with _provider_errors():
            if customer.provider_reference:
                self._client.v1.customers.update(
                    customer.provider_reference,
                    {"email": customer.email, "metadata": metadata},
                )
                return customer.provider_reference
            return self._client.v1.customers.create(
                {"email": customer.email, "metadata": metadata}
            ).id

    def start_checkout(
        self,
        *,
        payment: Payment,
        customer: Customer,
        contents: CheckoutContents,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutSession:
        """Create a Checkout Session that closes after PAYMENT_CHECKOUT_TTL_MINUTES.

        Delivery is the session's shipping charge. A discount is a one-off coupon
        of its exact amount, made first, so Stripe takes it off the items only and
        charges the payment's amount.
        """
        currency = payment.currency.lower()
        references = {"order": str(payment.order.token), "payment": str(payment.token)}
        expires_at = timezone.now() + timedelta(
            minutes=settings.PAYMENT_CHECKOUT_TTL_MINUTES
        )
        params: SessionCreateParams = {
            "mode": "payment",
            "customer": customer.provider_reference,
            "client_reference_id": references["order"],
            "line_items": [
                {
                    "quantity": item.quantity,
                    "price_data": {
                        "currency": currency,
                        "unit_amount": to_minor_units(item.unit_amount),
                        "product_data": {"name": item.name},
                    },
                }
                for item in contents.items
            ],
            "metadata": references,
            "payment_intent_data": {"metadata": references},
            "expires_at": int(expires_at.timestamp()),
            "integration_identifier": INTEGRATION_IDENTIFIER,
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        if contents.delivery:
            params["shipping_options"] = [
                {
                    "shipping_rate_data": {
                        "type": "fixed_amount",
                        "display_name": contents.delivery.name,
                        "fixed_amount": {
                            "amount": to_minor_units(contents.delivery.unit_amount),
                            "currency": currency,
                        },
                    }
                }
            ]
        with _provider_errors():
            if contents.discount:
                coupon = self._client.v1.coupons.create(
                    {
                        "amount_off": to_minor_units(contents.discount.amount),
                        "currency": currency,
                        "duration": "once",
                        "max_redemptions": 1,
                        "name": contents.discount.code[:COUPON_NAME_LENGTH],
                        "metadata": references,
                    }
                )
                params["discounts"] = [{"coupon": coupon.id}]
            session = self._client.v1.checkout.sessions.create(params)
        return CheckoutSession(
            reference=session.id, url=session.url or "", expires_at=expires_at
        )

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        """Retrieve the payment's Checkout Session and read its state."""
        with _provider_errors():
            session = self._client.v1.checkout.sessions.retrieve(
                payment.provider_reference
            )
        return _state(session=session.to_dict())

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        """Expire the payment's Checkout Session; one Stripe refuses is read instead."""
        try:
            session = self._client.v1.checkout.sessions.expire(
                payment.provider_reference
            )
        except stripe.InvalidRequestError:
            return self.get_checkout(payment=payment)
        except stripe.StripeError as exc:
            raise PaymentProviderError(str(exc)) from exc
        return _state(session=session.to_dict())

    def refund(self, *, payment: Payment) -> str:
        """Refund the payment's PaymentIntent in full; return the refund id."""
        with _provider_errors():
            refund = self._client.v1.refunds.create(
                {"payment_intent": payment.provider_data["payment_intent"]},
                {"idempotency_key": f"refund-{payment.token}"},
            )
        return refund.id

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> WebhookNotice:
        """Verify the Stripe-Signature header and read the event from the body."""
        try:
            self._client.construct_event(
                payload,
                headers.get(SIGNATURE_HEADER),
                settings.STRIPE_WEBHOOK_SECRET,
            )
        except (ValueError, stripe.SignatureVerificationError) as exc:
            raise WebhookSignatureError(str(exc)) from exc
        event = json.loads(payload)
        return WebhookNotice(
            event_id=event["id"], event_type=event["type"], payload=event
        )

    def checkout_update(self, *, payload: Mapping[str, Any]) -> CheckoutUpdate | None:
        """Read the Checkout Session a checkout.session event carries."""
        if not payload["type"].startswith(CHECKOUT_EVENT_PREFIX):
            return None
        session = payload["data"]["object"]
        if payload["type"] == PAYMENT_FAILED_EVENT:
            state = CheckoutState(status=Payment.Status.FAILED)
        else:
            state = _state(session=session)
        return CheckoutUpdate(reference=session["id"], state=state)

    def charge_update(self, *, payload: Mapping[str, Any]) -> ChargeUpdate | None:
        """Read a charge.refunded event or a dispute's created or closed event.

        The refunded share is the charge's refunded amount over what it captured,
        so a charge paid in another currency is read the same way.
        """
        charge = payload["data"]["object"]
        reference = charge.get("payment_intent") or ""
        if payload["type"] == CHARGE_REFUNDED_EVENT:
            captured = charge.get("amount_captured") or charge.get("amount") or 0
            share = (
                Decimal(charge["amount_refunded"]) / Decimal(captured)
                if captured
                else Decimal(1)
            )
            return ChargeUpdate(
                payment_reference=reference, refunded_share=min(share, Decimal(1))
            )
        if payload["type"] in DISPUTE_EVENTS:
            return ChargeUpdate(
                payment_reference=reference,
                dispute=charge.get("status") or "",
                dispute_reason=charge.get("reason") or "",
            )
        return None

    def offered_payment_methods(self) -> frozenset[str]:
        """Read the methods available in the account's default configuration.

        Checkout Sessions name no configuration, so Stripe uses the default one.
        Hosted Checkout shows Apple Pay and Google Pay with no domain setup.
        """
        with _provider_errors():
            configurations = self._client.v1.payment_method_configurations.list(
                {"limit": CONFIGURATION_PAGE_SIZE}
            )
        return _available_methods(
            configurations=[item.to_dict() for item in configurations.data]
        )


@contextmanager
def _provider_errors() -> Generator[None]:
    """Raise PaymentProviderError for any error the Stripe client raises."""
    try:
        yield
    except stripe.StripeError as exc:
        raise PaymentProviderError(str(exc)) from exc


def _state(*, session: Mapping[str, Any]) -> CheckoutState:
    """Read a Checkout Session, from the API or a webhook, into a CheckoutState.

    A completed session that is not paid yet is processing: its money arrives
    later, or an async_payment_failed event reports that it never will. A customer
    who chose to pay in their own currency is read in the currency the session
    was created in, which is what the store receives.
    """
    if session["status"] == "open":
        return CheckoutState(status=Payment.Status.PENDING)
    if session["status"] == "expired":
        return CheckoutState(status=Payment.Status.EXPIRED)
    if session["payment_status"] == "unpaid":
        return CheckoutState(status=Payment.Status.PROCESSING)
    conversion = session.get("currency_conversion")
    if conversion:
        amount, currency = conversion["amount_total"], conversion["source_currency"]
    else:
        amount, currency = session["amount_total"], session["currency"]
    return CheckoutState(
        status=Payment.Status.PAID,
        amount=from_minor_units(amount),
        currency=currency.upper(),
        payment_reference=session.get("payment_intent") or "",
    )


def _available_methods(*, configurations: list[Mapping[str, Any]]) -> frozenset[str]:
    """Return the available methods of the default configuration among configurations.

    Raises:
        PaymentProviderError: when none of them is the default.
    """
    default = next((item for item in configurations if item.get("is_default")), None)
    if default is None:
        raise PaymentProviderError(
            "The account has no default payment method configuration."
        )
    return frozenset(
        name
        for name, value in default.items()
        if isinstance(value, Mapping) and value.get("available") is True
    )
