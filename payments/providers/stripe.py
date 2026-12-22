import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any

import stripe
from django.conf import settings
from django.utils import timezone
from stripe.params.checkout import (
    SessionCreateParams,
    SessionCreateParamsLineItem,
    SessionCreateParamsLineItemPriceDataProductData,
    SessionCreateParamsShippingOptionShippingRateData,
)

from common.money import from_minor_units, to_minor_units
from payments.models import Customer, Payment
from payments.providers.base import (
    ChargeUpdate,
    CheckoutContents,
    CheckoutItem,
    CheckoutSession,
    CheckoutState,
    CheckoutUpdate,
    MissingReferenceError,
    PaymentProviderError,
    WebhookNotice,
    WebhookSignatureError,
    is_customer_waiting,
)

CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 15
NETWORK_RETRIES = 1
WAITING_CONNECT_TIMEOUT_SECONDS = 2
WAITING_READ_TIMEOUT_SECONDS = 9
INTEGRATION_IDENTIFIER = "hosted_checkout_qmxtrvbz"
SIGNATURE_HEADER = "Stripe-Signature"
MISSING_CODE = "resource_missing"
CHECKOUT_EVENT_PREFIX = "checkout.session."
PAYMENT_FAILED_EVENT = "checkout.session.async_payment_failed"
CHARGE_REFUNDED_EVENT = "charge.refunded"
DISPUTE_EVENTS = ("charge.dispute.created", "charge.dispute.closed")
REFUND_EVENTS = ("refund.failed", "charge.refund.updated")
REFUND_FAILED = "failed"
REFUND_FAILURE_UNKNOWN = "unknown"
COUPON_NAME_LENGTH = 40
CONFIGURATION_PAGE_SIZE = 100
BUSINESS_DAY = "business_day"
SECURE_SCHEME = "https://"


class StripeProvider:
    """Stripe's hosted Checkout page.

    The payment methods offered are those enabled in the Stripe Dashboard.

    Calls made while a customer waits (payments.providers.base.customer_waiting) go
    through a client with short time limits and no retry: the longest chain of a
    checkout request is five calls, which stays under the web server's 60 seconds. A
    customer deleted in Stripe adds one, which Stripe refuses at once. The sweeps and
    webhook tasks use the patient client, which retries once.
    """

    name = "stripe"

    def __init__(self) -> None:
        self._client = stripe.StripeClient(
            settings.STRIPE_SECRET_KEY,
            max_network_retries=NETWORK_RETRIES,
            http_client=stripe.RequestsClient(
                timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS)
            ),
        )
        self._waiting_client = stripe.StripeClient(
            settings.STRIPE_SECRET_KEY,
            max_network_retries=0,
            http_client=stripe.RequestsClient(
                timeout=(WAITING_CONNECT_TIMEOUT_SECONDS, WAITING_READ_TIMEOUT_SECONDS)
            ),
        )

    @property
    def _api(self) -> stripe.StripeClient:
        """Return the client whose time limits fit the caller."""
        return self._waiting_client if is_customer_waiting() else self._client

    def save_customer(self, *, customer: Customer) -> str:
        """Create or update the Stripe Customer and return its id.

        One that was deleted in Stripe is replaced by a new one.
        """
        metadata = {"user_id": str(customer.user_id)} if customer.user_id else {}
        with _provider_errors():
            if customer.provider_reference:
                try:
                    self._api.v1.customers.update(
                        customer.provider_reference,
                        {"email": customer.email, "metadata": metadata},
                    )
                    return customer.provider_reference
                except stripe.InvalidRequestError as exc:
                    if exc.code != MISSING_CODE:
                        raise
            return self._api.v1.customers.create(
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
        """Create a Checkout Session that expires after PAYMENT_CHECKOUT_TTL_MINUTES.

        Delivery is sent as a shipping option, with its arrival window in business
        days, and the discount as a single-use coupon of its exact amount, so Stripe
        applies the discount to the items only. Each line shows its description and,
        when the URL is https, its photo, and carries its SKU in its metadata.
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
                _line_item(item=item, currency=currency) for item in contents.items
            ],
            "metadata": references,
            "payment_intent_data": {"metadata": references},
            "expires_at": int(expires_at.timestamp()),
            "integration_identifier": INTEGRATION_IDENTIFIER,
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        if contents.delivery:
            rate: SessionCreateParamsShippingOptionShippingRateData = {
                "type": "fixed_amount",
                "display_name": contents.delivery.name,
                "fixed_amount": {
                    "amount": to_minor_units(contents.delivery.unit_amount),
                    "currency": currency,
                },
            }
            if contents.min_delivery_days and contents.max_delivery_days:
                rate["delivery_estimate"] = {
                    "minimum": {
                        "unit": BUSINESS_DAY,
                        "value": contents.min_delivery_days,
                    },
                    "maximum": {
                        "unit": BUSINESS_DAY,
                        "value": contents.max_delivery_days,
                    },
                }
            params["shipping_options"] = [{"shipping_rate_data": rate}]
        with _provider_errors():
            if contents.discount:
                coupon = self._api.v1.coupons.create(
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
            session = self._api.v1.checkout.sessions.create(params)
        return CheckoutSession(
            reference=session.id, url=session.url or "", expires_at=expires_at
        )

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        """Retrieve the payment's Checkout Session and return its state."""
        with _provider_errors():
            session = self._api.v1.checkout.sessions.retrieve(
                payment.provider_reference
            )
        return _state(session=session.to_dict())

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        """Expire the Checkout Session; return its current state if Stripe refuses."""
        sessions = self._api.v1.checkout.sessions
        with _provider_errors():
            try:
                session = sessions.expire(payment.provider_reference)
            except stripe.InvalidRequestError:
                session = sessions.retrieve(payment.provider_reference)
        return _state(session=session.to_dict())

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> WebhookNotice:
        """Verify the Stripe-Signature header and parse the event."""
        try:
            self._client.construct_event(
                payload,
                headers.get(SIGNATURE_HEADER),
                settings.STRIPE_WEBHOOK_SECRET,
            )
        except (TypeError, ValueError, stripe.SignatureVerificationError) as exc:
            raise WebhookSignatureError(str(exc)) from exc
        event = json.loads(payload)
        return WebhookNotice(
            event_id=event["id"], event_type=event["type"], payload=event
        )

    def checkout_update(self, *, payload: Mapping[str, Any]) -> CheckoutUpdate | None:
        """Parse the Checkout Session of a checkout.session event."""
        if not payload["type"].startswith(CHECKOUT_EVENT_PREFIX):
            return None
        session = payload["data"]["object"]
        if payload["type"] == PAYMENT_FAILED_EVENT:
            state = CheckoutState(status=Payment.Status.FAILED)
        else:
            state = _state(session=session)
        return CheckoutUpdate(reference=session["id"], state=state)

    def charge_update(self, *, payload: Mapping[str, Any]) -> ChargeUpdate | None:
        """Parse a charge.refunded, dispute or failed refund event.

        The refunded share is amount_refunded over amount_captured, which makes it
        independent of the charge's currency. A refund event counts only once the
        refund's status is failed.
        """
        charge = payload["data"]["object"]
        reference = charge.get("payment_intent") or ""
        if payload["type"] in REFUND_EVENTS:
            if charge.get("status") != REFUND_FAILED:
                return None
            return ChargeUpdate(
                payment_reference=reference,
                refund_failure=charge.get("failure_reason") or REFUND_FAILURE_UNKNOWN,
                refund_reference=charge.get("id") or "",
            )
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
        """Return the methods available in the account's default configuration.

        Checkout Sessions are created without a configuration, so Stripe uses the
        default one. Hosted Checkout needs no domain setup for Apple Pay and Google Pay.
        """
        with _provider_errors():
            configurations = self._api.v1.payment_method_configurations.list(
                {"limit": CONFIGURATION_PAGE_SIZE}
            )
        return _available_methods(
            configurations=[item.to_dict() for item in configurations.data]
        )


def _line_item(*, item: CheckoutItem, currency: str) -> SessionCreateParamsLineItem:
    """Convert a CheckoutItem into a Checkout Session line item.

    Stripe refuses an empty description, and its page loads the photo from Stripe's
    servers, so an empty field is left out and so is a photo that is not on https.
    """
    product: SessionCreateParamsLineItemPriceDataProductData = {"name": item.name}
    if item.description:
        product["description"] = item.description
    if item.image_url.startswith(SECURE_SCHEME):
        product["images"] = [item.image_url]
    line: SessionCreateParamsLineItem = {
        "quantity": item.quantity,
        "price_data": {
            "currency": currency,
            "unit_amount": to_minor_units(item.unit_amount),
            "product_data": product,
        },
    }
    if item.sku:
        line["metadata"] = {"sku": item.sku}
    return line


@contextmanager
def _provider_errors() -> Generator[None]:
    """Convert any Stripe client error into PaymentProviderError."""
    try:
        yield
    except stripe.StripeError as exc:
        if exc.code == MISSING_CODE:
            raise MissingReferenceError(str(exc)) from exc
        raise PaymentProviderError(str(exc)) from exc


def _state(*, session: Mapping[str, Any]) -> CheckoutState:
    """Convert a Checkout Session, from the API or a webhook, into a CheckoutState.

    A completed but unpaid session is processing: the funds arrive later, or an
    async_payment_failed event reports the failure. If the customer paid in a converted
    currency, the amount is read in the session's source currency.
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
    """Return the available methods of the default configuration.

    Raises:
        PaymentProviderError: when no configuration is the default.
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
