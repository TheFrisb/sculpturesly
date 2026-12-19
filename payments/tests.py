import hashlib
import hmac
import json
import time
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import stripe
from django.contrib import admin
from django.core.exceptions import ImproperlyConfigured
from django.db import connections
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from common.money import two_decimal_currency
from mailer.models import OutboundEmail
from orders.models import Order
from payments.admin import NeedsRefundFilter, PaymentAdmin
from payments.checks import check_payment_provider, check_stripe_keys
from payments.exceptions import (
    PaymentAmountChangedError,
    PaymentDeclinedError,
    PaymentRefusalsExceededError,
    PaymentUnavailableError,
)
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent
from payments.providers.base import (
    CheckoutContents,
    CheckoutItem,
    CheckoutSession,
    CheckoutState,
    CheckoutUpdate,
    OnPagePaymentProvider,
    PaymentForm,
    PaymentProviderError,
    PaymentRefusedError,
    ResumablePaymentProvider,
    customer_waiting,
)
from payments.providers.dummy import DummyProvider
from payments.providers.stripe import StripeProvider
from payments.providers.stripe_elements import (
    INTEGRATION,
    REFUSED_MESSAGE,
    STRIPE_JS,
    TOKEN_REASON,
    StripeElementsProvider,
    _intent_state,
)
from payments.selectors import (
    PaymentState,
    get_order_payment_state,
    get_payment_form,
)
from payments.services import (
    CHARGE_LOCK,
    REFUSAL_ALERT_NOTE,
    _apply_state,
    _checkout_contents,
    close_order_payment,
    close_refused_payment,
    pay_order,
    pending_approval,
    process_webhook_event,
    strip_old_webhook_payloads,
    sync_due_payments,
)
from payments.tasks import close_refused_payment_task

RETURN_URL = "https://shop.example/checkout/thank-you/x/"
TEN = Decimal("10.00")


def make_order(**fields: object) -> Order:
    values = {
        "email": "anna@example.com",
        "currency": "EUR",
        "subtotal": 10,
        "shipping_price": 0,
        "total": 10,
    }
    return Order.objects.create(**{**values, **fields})


def paid_state(*, amount: Decimal = TEN) -> CheckoutState:
    return CheckoutState(
        status=Payment.Status.PAID,
        amount=amount,
        currency="EUR",
        payment_reference="pi_1",
    )


class FakeOnPageProvider:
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


class OnPageTestCase(TestCase):
    def setUp(self) -> None:
        self.provider = FakeOnPageProvider()
        for target in ("services", "selectors"):
            patcher = patch(
                f"payments.{target}.get_payment_provider", return_value=self.provider
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("payments.services.notify_payment_problem")
        self.notify = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("payments.services.notify_payment_refusals")
        self.notify_refusals = patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch("payments.services.notify_payment_unmatched")
        self.notify_unmatched = patcher.start()
        self.addCleanup(patcher.stop)

    def approval(self, order: Order) -> Payment:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        return self.pay(order).payment

    def refuse(self, order: Order) -> None:
        self.provider.confirmed = PaymentRefusedError(
            reason="card_declined", customer_message="Your card was declined."
        )
        with self.assertRaises(PaymentDeclinedError):
            self.pay(order)

    def pay(self, order: Order, *, shown: Decimal | None = TEN) -> Any:
        return pay_order(
            order=order,
            confirmation="ctoken_1",
            shown_amount=shown,
            return_url=RETURN_URL,
        )


class PayOrderTests(OnPageTestCase):
    @override_settings(PAYMENT_REFUSAL_LIMIT=2, PAYMENT_REFUSAL_ALERT=100)
    def test_an_email_refused_too_often_is_not_charged_again(self) -> None:
        self.refuse(make_order())
        self.refuse(make_order())
        order = make_order()
        calls = len(self.provider.calls)
        with self.assertRaises(PaymentRefusalsExceededError):
            self.pay(order)
        self.assertEqual(len(self.provider.calls), calls)
        self.assertFalse(Payment.objects.filter(order=order).exists())
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, state=paid_state()
        )
        other = make_order(email="bram@example.com")
        self.assertEqual(self.pay(other).payment.status, Payment.Status.PAID)

    @override_settings(PAYMENT_REFUSAL_LIMIT=2, PAYMENT_REFUSAL_WINDOW_MINUTES=60)
    def test_old_refusals_and_other_failures_do_not_count(self) -> None:
        self.refuse(make_order())
        self.refuse(make_order())
        PaymentEvent.objects.update(created_at=timezone.now() - timedelta(minutes=61))
        self.provider.opened = PaymentProviderError("down")
        with self.assertRaises(PaymentUnavailableError):
            self.pay(make_order())
        self.provider.opened = CheckoutSession(
            reference="pi_1", url="", expires_at=timezone.now() + timedelta(hours=1)
        )
        self.refuse(make_order())

    @override_settings(PAYMENT_REFUSAL_LIMIT=100, PAYMENT_REFUSAL_ALERT=2)
    def test_the_store_is_told_when_refusals_pile_up(self) -> None:
        self.refuse(make_order(email="a@example.com"))
        self.notify_refusals.assert_not_called()
        self.refuse(make_order(email="b@example.com"))
        self.notify_refusals.assert_called_once_with(count=2, minutes=60)
        self.refuse(make_order(email="c@example.com"))
        self.notify_refusals.assert_called_once()

    def test_a_paid_charge_marks_the_order_paid_at_once(self) -> None:
        order = make_order()
        attempt = self.pay(order)
        order.refresh_from_db()
        self.assertEqual(attempt.client_secret, "")
        self.assertEqual(attempt.payment.status, Payment.Status.PAID)
        self.assertEqual(attempt.payment.provider_reference, "pi_1")
        self.assertEqual(attempt.payment.provider_data["payment_intent"], "pi_1")
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.provider.calls, ["open", "confirm:pi_1:ctoken_1"])

    def test_the_reference_is_stored_before_the_charge(self) -> None:
        order = make_order()
        self.provider.confirmed = PaymentProviderError("timeout")
        with self.assertRaises(PaymentUnavailableError):
            self.pay(order)
        payment = Payment.objects.get(order=order)
        self.assertEqual(payment.status, Payment.Status.PENDING)
        self.assertEqual(payment.provider_reference, "pi_1")
        self.assertIsNotNone(payment.expires_at)

    def test_an_approval_keeps_the_payment_pending_with_its_secret(self) -> None:
        order = make_order()
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        attempt = self.pay(order)
        order.refresh_from_db()
        self.assertEqual(attempt.client_secret, "pi_1_secret_x")
        self.assertEqual(attempt.payment.status, Payment.Status.PENDING)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)

    def test_a_processing_charge_is_recorded(self) -> None:
        order = make_order()
        self.provider.confirmed = CheckoutSession(
            reference="pi_1",
            url="",
            expires_at=None,
            state=CheckoutState(status=Payment.Status.PROCESSING),
        )
        self.assertEqual(self.pay(order).payment.status, Payment.Status.PROCESSING)

    def test_a_processing_charge_that_is_canceled_alerts_the_store(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1",
            url="",
            expires_at=None,
            state=CheckoutState(status=Payment.Status.PROCESSING),
        )
        processing = self.pay(make_order()).payment
        _apply_state(
            payment=processing, state=CheckoutState(status=Payment.Status.CANCELED)
        )
        self.notify.assert_called_once()
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="secret"
        )
        pending = self.pay(make_order()).payment
        _apply_state(
            payment=pending, state=CheckoutState(status=Payment.Status.CANCELED)
        )
        self.notify.assert_called_once()

    def test_a_refused_card_fails_quietly_with_its_reason(self) -> None:
        order = make_order()
        self.provider.confirmed = PaymentRefusedError(
            reason="insufficient_funds",
            customer_message="Your card has insufficient funds.",
        )
        with self.assertRaises(PaymentDeclinedError) as raised:
            self.pay(order)
        payment = Payment.objects.get(order=order)
        event = PaymentEvent.objects.get(payment=payment, kind=Payment.Status.FAILED)
        self.assertEqual(
            raised.exception.messages[0],
            "Your card has insufficient funds. Nothing has been charged.",
        )
        self.assertEqual(payment.status, Payment.Status.FAILED)
        self.assertEqual(event.message, "insufficient_funds")
        self.notify.assert_not_called()
        self.assertIsNone(close_order_payment(order=order))
        self.assertNotIn("expire", self.provider.calls)

    def test_a_changed_total_is_refused_before_anything_is_created(self) -> None:
        order = make_order()
        for shown in (Decimal("9.99"), None):
            with (
                self.subTest(shown=shown),
                self.assertRaises(PaymentAmountChangedError),
            ):
                self.pay(order, shown=shown)
        self.assertFalse(Payment.objects.exists())
        self.assertEqual(self.provider.calls, [])

    def test_an_order_with_nothing_to_pay_is_paid_without_the_provider(self) -> None:
        order = make_order(subtotal=0, total=0)
        attempt = self.pay(order, shown=Decimal("0.00"))
        order.refresh_from_db()
        self.assertEqual(attempt.payment.status, Payment.Status.PAID)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.provider.calls, [])

    def test_a_payment_that_cannot_be_opened_fails_and_alerts(self) -> None:
        order = make_order()
        self.provider.opened = PaymentProviderError("down")
        with self.assertRaises(PaymentUnavailableError):
            self.pay(order)
        self.assertEqual(Payment.objects.get().status, Payment.Status.FAILED)
        self.notify.assert_called_once()

    def test_a_hosted_provider_cannot_charge_from_the_page(self) -> None:
        hosted = SimpleNamespace(name="hosted")
        with (
            patch("payments.services.get_payment_provider", return_value=hosted),
            self.assertRaises(PaymentUnavailableError),
        ):
            self.pay(make_order())
        self.assertFalse(Payment.objects.exists())


class UnknownOutcomeTests(OnPageTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = make_order()
        self.provider.confirmed = PaymentProviderError("timeout")
        with self.assertRaises(PaymentUnavailableError):
            self.pay(self.order)

    def test_closing_cancels_a_charge_that_did_not_go_through(self) -> None:
        self.assertIsNone(close_order_payment(order=self.order))
        self.assertEqual(Payment.objects.get().status, Payment.Status.CANCELED)

    def test_closing_finds_a_charge_that_went_through(self) -> None:
        self.provider.closed = paid_state()
        state = close_order_payment(order=self.order)
        self.order.refresh_from_db()
        self.assertEqual(state, PaymentState.CONFIRMED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)

    def test_the_order_is_kept_while_the_provider_is_unreachable(self) -> None:
        self.provider.closed = PaymentProviderError("down")
        with self.assertRaises(PaymentUnavailableError):
            close_order_payment(order=self.order)
        self.assertEqual(Payment.objects.get().status, Payment.Status.PENDING)

    def test_a_charge_running_in_another_request_is_not_closed(self) -> None:
        other = connections.create_connection("default")
        self.addCleanup(other.close)
        with other.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_lock(%s, hashtext(%s))",
                [CHARGE_LOCK, str(self.order.pk)],
            )
        self.provider.calls.clear()
        with self.assertRaises(PaymentUnavailableError):
            close_order_payment(order=self.order)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(Payment.objects.get().status, Payment.Status.PENDING)
        with other.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock_all()")
        self.assertIsNone(close_order_payment(order=self.order))


class PaymentStateTests(OnPageTestCase):
    def test_the_form_is_offered_only_by_an_on_page_provider(self) -> None:
        self.assertEqual(get_payment_form(), self.provider.payment_form())
        with patch(
            "payments.selectors.get_payment_provider",
            return_value=SimpleNamespace(name="hosted"),
        ):
            self.assertIsNone(get_payment_form())

    def test_a_closed_payment_leaves_the_order_unpaid(self) -> None:
        order = make_order()
        payment = Payment.objects.create(
            order=order, provider="stripe", currency="EUR", amount=10
        )
        self.assertEqual(get_order_payment_state(order=order), PaymentState.CONFIRMING)
        for status in (
            Payment.Status.FAILED,
            Payment.Status.EXPIRED,
            Payment.Status.CANCELED,
        ):
            with self.subTest(status=status):
                Payment.objects.filter(pk=payment.pk).update(status=status)
                self.assertEqual(
                    get_order_payment_state(order=order), PaymentState.UNPAID
                )

    def test_a_late_charge_on_a_canceled_payment_is_still_recorded(self) -> None:
        order = make_order()
        payment = Payment.objects.create(
            order=order,
            provider="stripe",
            provider_reference="pi_1",
            status=Payment.Status.CANCELED,
            currency="EUR",
            amount=10,
        )
        event = WebhookEvent.objects.create(
            provider="stripe",
            event_id="evt_1",
            event_type="payment_intent.succeeded",
            payload={"type": "payment_intent.succeeded"},
        )
        for _ in range(2):
            process_webhook_event(event=event)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PAID)
        paid = PaymentEvent.objects.filter(payment=payment, kind=Payment.Status.PAID)
        self.assertEqual(paid.count(), 1)

    def test_the_sweep_closes_an_approval_nobody_finished(self) -> None:
        order = make_order()
        payment = Payment.objects.create(
            order=order,
            provider="stripe",
            provider_reference="pi_1",
            currency="EUR",
            amount=10,
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        self.assertEqual(sync_due_payments(), 1)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.CANCELED)
        self.notify.assert_not_called()


def intent(status: str, **fields: Any) -> dict[str, Any]:
    return {
        "id": "pi_1",
        "status": status,
        "amount_received": 1000,
        "currency": "eur",
        "client_secret": "pi_1_secret_x",
        "metadata": {"integration": INTEGRATION},
        **fields,
    }


def stripe_object(data: dict[str, Any]) -> MagicMock:
    return MagicMock(id=data["id"], to_dict=MagicMock(return_value=data))


@override_settings(STRIPE_SECRET_KEY="sk_test_x", PAYMENT_CHECKOUT_TTL_MINUTES=60)
class StripeProviderTests(SimpleTestCase):
    def setUp(self) -> None:
        self.provider = StripeProvider()
        self.client_mock = MagicMock()
        self.provider._client = self.client_mock
        self.sessions = self.client_mock.v1.checkout.sessions
        self.sessions.create.return_value = MagicMock(
            id="cs_1", url="https://checkout.stripe.com/c/cs_1"
        )
        self.payment = Payment(
            order=Order(pk=7, email="anna@example.com", currency="EUR", total=TEN),
            provider="stripe",
            currency="EUR",
            amount=TEN,
        )

    def start(self, contents: CheckoutContents) -> dict[str, Any]:
        self.provider.start_checkout(
            payment=self.payment,
            customer=Customer(provider_reference="cus_1"),
            contents=contents,
            success_url="https://shop.example/done/",
            cancel_url="https://shop.example/cancel/",
        )
        return self.sessions.create.call_args.args[0]

    def test_a_line_shows_its_variant_and_photo_and_keeps_its_sku(self) -> None:
        params = self.start(
            CheckoutContents(
                items=[
                    CheckoutItem(
                        name="Heron",
                        unit_amount=TEN,
                        quantity=2,
                        description="Bronze",
                        image_url="https://shop.example/media/heron.jpg",
                        sku="HERON",
                    )
                ]
            )
        )
        line = params["line_items"][0]
        self.assertEqual(line["quantity"], 2)
        self.assertEqual(line["price_data"]["unit_amount"], 1000)
        self.assertEqual(
            line["price_data"]["product_data"],
            {
                "name": "Heron",
                "description": "Bronze",
                "images": ["https://shop.example/media/heron.jpg"],
            },
        )
        self.assertEqual(line["metadata"], {"sku": "HERON"})

    def test_empty_fields_and_a_photo_off_https_are_left_out(self) -> None:
        params = self.start(
            CheckoutContents(
                items=[
                    CheckoutItem(
                        name="Heron",
                        unit_amount=TEN,
                        quantity=1,
                        image_url="http://localhost:8000/media/heron.jpg",
                    )
                ]
            )
        )
        line = params["line_items"][0]
        self.assertEqual(line["price_data"]["product_data"], {"name": "Heron"})
        self.assertNotIn("metadata", line)

    def test_delivery_shows_its_arrival_window_in_business_days(self) -> None:
        delivery = CheckoutItem(name="Delivery", unit_amount=Decimal(0), quantity=1)
        params = self.start(
            CheckoutContents(
                items=[CheckoutItem(name="Heron", unit_amount=TEN, quantity=1)],
                delivery=delivery,
                min_delivery_days=3,
                max_delivery_days=6,
            )
        )
        rate = params["shipping_options"][0]["shipping_rate_data"]
        self.assertEqual(rate["fixed_amount"], {"amount": 0, "currency": "eur"})
        self.assertEqual(
            rate["delivery_estimate"],
            {
                "minimum": {"unit": "business_day", "value": 3},
                "maximum": {"unit": "business_day", "value": 6},
            },
        )

    def test_delivery_without_a_window_has_no_estimate(self) -> None:
        params = self.start(
            CheckoutContents(
                items=[CheckoutItem(name="Heron", unit_amount=TEN, quantity=1)],
                delivery=CheckoutItem(name="Delivery", unit_amount=TEN, quantity=1),
            )
        )
        rate = params["shipping_options"][0]["shipping_rate_data"]
        self.assertNotIn("delivery_estimate", rate)


@override_settings(
    STRIPE_SECRET_KEY="sk_test_x",
    STRIPE_PUBLISHABLE_KEY="pk_test_x",
    SITE_URL="https://shop.example",
    PAYMENT_CHECKOUT_TTL_MINUTES=60,
)
class StripeElementsProviderTests(SimpleTestCase):
    def setUp(self) -> None:
        self.provider = StripeElementsProvider()
        self.client_mock = MagicMock()
        self.provider._client = self.client_mock
        self.intents = self.client_mock.v1.payment_intents
        self.payment = Payment(
            provider="stripe",
            provider_reference="pi_1",
            currency="EUR",
            amount=TEN,
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def test_it_is_an_on_page_provider_and_the_hosted_one_is_not(self) -> None:
        self.assertIsInstance(self.provider, OnPagePaymentProvider)
        self.assertNotIsInstance(StripeProvider(), OnPagePaymentProvider)
        self.assertEqual(self.provider.name, StripeProvider.name)

    def test_it_needs_a_publishable_key(self) -> None:
        with (
            override_settings(STRIPE_PUBLISHABLE_KEY=""),
            self.assertRaises(ImproperlyConfigured),
        ):
            StripeElementsProvider()

    def test_intent_states(self) -> None:
        cases = {
            "succeeded": Payment.Status.PAID,
            "processing": Payment.Status.PROCESSING,
            "canceled": Payment.Status.CANCELED,
            "requires_action": Payment.Status.PENDING,
            "requires_payment_method": Payment.Status.PENDING,
            "requires_confirmation": Payment.Status.PENDING,
        }
        for status, expected in cases.items():
            with self.subTest(status=status):
                self.assertEqual(_intent_state(intent=intent(status)).status, expected)
        paid = _intent_state(intent=intent("succeeded"))
        self.assertEqual((paid.amount, paid.currency), (TEN, "EUR"))
        self.assertEqual(paid.payment_reference, "pi_1")

    def test_opening_creates_an_unconfirmed_intent_of_the_exact_amount(self) -> None:
        order = Order(pk=7, email="anna@example.com", currency="EUR", total=TEN)
        payment = Payment(order=order, provider="stripe", currency="EUR", amount=TEN)
        self.intents.create.return_value = stripe_object(
            intent("requires_payment_method")
        )
        session = self.provider.open_checkout(
            payment=payment, customer=Customer(provider_reference="cus_1")
        )
        params, options = self.intents.create.call_args.args
        self.assertEqual(session.reference, "pi_1")
        self.assertEqual((params["amount"], params["currency"]), (1000, "eur"))
        self.assertEqual(params["customer"], "cus_1")
        self.assertEqual(params["metadata"]["integration"], INTEGRATION)
        self.assertNotIn("confirm", params)
        self.assertNotIn("payment_method_types", params)
        self.assertEqual(options["idempotency_key"], f"payment-{payment.token}")

    def test_confirming_returns_the_outcome(self) -> None:
        self.intents.confirm.return_value = stripe_object(intent("succeeded"))
        session = self.provider.confirm_checkout(
            payment=self.payment, confirmation="ctoken_1", return_url=RETURN_URL
        )
        reference, params, options = self.intents.confirm.call_args.args
        self.assertEqual(reference, "pi_1")
        self.assertEqual(
            params, {"confirmation_token": "ctoken_1", "return_url": RETURN_URL}
        )
        self.assertEqual(options["idempotency_key"], f"confirm-{self.payment.token}")
        self.assertEqual(session.state, paid_state())
        self.assertEqual(session.client_secret, "")

    def test_confirming_hands_over_the_secret_when_approval_is_needed(self) -> None:
        self.intents.confirm.return_value = stripe_object(intent("requires_action"))
        session = self.provider.confirm_checkout(
            payment=self.payment, confirmation="ctoken_1", return_url=RETURN_URL
        )
        self.assertIsNone(session.state)
        self.assertEqual(session.client_secret, "pi_1_secret_x")

    def test_a_declined_card_is_refused_and_its_intent_canceled(self) -> None:
        error = stripe.CardError(
            "Your card was declined.",
            "payment_method",
            "card_declined",
            json_body={
                "error": {
                    "code": "card_declined",
                    "decline_code": "insufficient_funds",
                    "message": "Your card has insufficient funds.",
                    "type": "card_error",
                }
            },
        )
        self.intents.confirm.side_effect = error
        with self.assertRaises(PaymentRefusedError) as raised:
            self.provider.confirm_checkout(
                payment=self.payment, confirmation="ctoken_1", return_url=RETURN_URL
            )
        self.assertEqual(raised.exception.reason, "insufficient_funds")
        self.assertTrue(raised.exception.customer_message)
        self.intents.cancel.assert_called_once_with("pi_1")

    def test_a_token_stripe_rejects_is_refused_quietly(self) -> None:
        self.intents.confirm.side_effect = stripe.InvalidRequestError(
            "No such confirmationtoken: 'x'", "confirmation_token", "resource_missing"
        )
        with self.assertRaises(PaymentRefusedError) as raised:
            self.provider.confirm_checkout(
                payment=self.payment, confirmation="x", return_url=RETURN_URL
            )
        self.assertEqual(raised.exception.reason, TOKEN_REASON)
        self.intents.cancel.assert_called_once_with("pi_1")
        self.intents.confirm.side_effect = stripe.InvalidRequestError(
            "Invalid return_url", "return_url"
        )
        with self.assertRaises(PaymentProviderError) as raised:
            self.provider.confirm_checkout(
                payment=self.payment, confirmation="x", return_url=RETURN_URL
            )
        self.assertNotIsInstance(raised.exception, PaymentRefusedError)
        self.intents.cancel.assert_called_once()

    def test_another_stripe_error_leaves_the_intent_for_the_caller(self) -> None:
        self.intents.confirm.side_effect = stripe.APIConnectionError("timeout")
        with self.assertRaises(PaymentProviderError) as raised:
            self.provider.confirm_checkout(
                payment=self.payment, confirmation="ctoken_1", return_url=RETURN_URL
            )
        self.assertNotIsInstance(raised.exception, PaymentRefusedError)
        self.intents.cancel.assert_not_called()

    def test_an_open_intent_stays_pending_until_it_fails_or_is_late(self) -> None:
        self.intents.retrieve.return_value = stripe_object(intent("requires_action"))
        self.intents.cancel.return_value = stripe_object(intent("canceled"))
        state = self.provider.get_checkout(payment=self.payment)
        self.assertEqual(state.status, Payment.Status.PENDING)
        self.intents.cancel.assert_not_called()
        self.payment.expires_at = timezone.now() - timedelta(minutes=1)
        state = self.provider.get_checkout(payment=self.payment)
        self.assertEqual(state.status, Payment.Status.CANCELED)
        self.intents.cancel.assert_called_once_with("pi_1")

    def test_a_failed_attempt_is_canceled_when_checked(self) -> None:
        self.intents.retrieve.return_value = stripe_object(
            intent("requires_payment_method", last_payment_error={"code": "x"})
        )
        self.intents.cancel.return_value = stripe_object(intent("canceled"))
        state = self.provider.get_checkout(payment=self.payment)
        self.assertEqual(state.status, Payment.Status.CANCELED)

    def test_closing_a_paid_intent_returns_it_as_paid(self) -> None:
        self.intents.cancel.side_effect = stripe.InvalidRequestError("paid", "intent")
        self.intents.retrieve.return_value = stripe_object(intent("succeeded"))
        state = self.provider.expire_checkout(payment=self.payment)
        self.assertEqual(state.status, Payment.Status.PAID)

    def test_hosted_sessions_are_still_read_and_closed(self) -> None:
        self.payment.provider_reference = "cs_1"
        sessions = self.client_mock.v1.checkout.sessions
        sessions.retrieve.return_value = stripe_object(
            {"id": "cs_1", "status": "open", "payment_status": "unpaid"}
        )
        sessions.expire.return_value = stripe_object(
            {"id": "cs_1", "status": "expired", "payment_status": "unpaid"}
        )
        self.assertEqual(
            self.provider.get_checkout(payment=self.payment).status,
            Payment.Status.PENDING,
        )
        self.assertEqual(
            self.provider.expire_checkout(payment=self.payment).status,
            Payment.Status.EXPIRED,
        )
        self.intents.retrieve.assert_not_called()
        self.intents.cancel.assert_not_called()

    def test_webhooks_of_this_integration_and_of_hosted_sessions(self) -> None:
        ours = {
            "type": "payment_intent.succeeded",
            "data": {"object": intent("succeeded")},
        }
        hosted = {
            "type": "payment_intent.succeeded",
            "data": {"object": intent("succeeded", metadata={"order": "x"})},
        }
        session = {
            "type": "checkout.session.expired",
            "data": {
                "object": {
                    "id": "cs_1",
                    "status": "expired",
                    "payment_status": "unpaid",
                }
            },
        }
        self.assertEqual(
            self.provider.checkout_update(payload=ours),
            CheckoutUpdate(reference="pi_1", state=paid_state()),
        )
        self.assertIsNone(self.provider.checkout_update(payload=hosted))
        self.assertIsNone(self.provider.charge_update(payload=hosted))
        self.assertEqual(
            self.provider.checkout_update(payload=session),
            CheckoutUpdate(
                reference="cs_1", state=CheckoutState(status=Payment.Status.EXPIRED)
            ),
        )

    def test_wallets_are_offered_only_on_a_registered_domain(self) -> None:
        available = {"available": True}
        self.client_mock.v1.payment_method_configurations.list.return_value = MagicMock(
            data=[
                stripe_object(
                    {
                        "id": "pmc_1",
                        "is_default": True,
                        "card": available,
                        "apple_pay": available,
                        "google_pay": available,
                    }
                )
            ]
        )
        domains = self.client_mock.v1.payment_method_domains.list
        domains.return_value = MagicMock(data=[])
        self.assertEqual(self.provider.offered_payment_methods(), {"card"})
        domains.return_value = MagicMock(
            data=[
                stripe_object(
                    {
                        "id": "pmd_1",
                        "apple_pay": {"status": "active"},
                        "google_pay": {"status": "inactive"},
                    }
                )
            ]
        )
        self.assertEqual(self.provider.offered_payment_methods(), {"card", "apple_pay"})
        self.assertEqual(domains.call_args.args[0]["domain_name"], "shop.example")


class PendingApprovalTests(OnPageTestCase):
    def test_an_open_approval_hands_its_secret_back_and_cancels_nothing(self) -> None:
        order = make_order()
        self.approval(order)
        self.assertEqual(pending_approval(order=order), "pi_1_secret_x")
        self.assertEqual(Payment.objects.get().status, Payment.Status.PENDING)
        self.assertNotIn("expire", self.provider.calls)
        self.assertNotIn("get", self.provider.calls)

    def test_a_payment_found_paid_marks_the_order_and_has_no_secret(self) -> None:
        order = make_order()
        self.approval(order)
        self.provider.resumed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, state=paid_state()
        )
        self.assertIsNone(pending_approval(order=order))
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)

    def test_nothing_to_approve_has_no_secret(self) -> None:
        order = make_order()
        self.assertIsNone(pending_approval(order=order))
        payment = self.approval(order)
        pending = CheckoutState(status=Payment.Status.PENDING)
        self.provider.resumed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, state=pending
        )
        self.assertIsNone(pending_approval(order=order))
        self.provider.resumed = replace(self.provider.resumed, client_secret="secret")
        Payment.objects.filter(pk=payment.pk).update(
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        self.assertIsNone(pending_approval(order=order))
        self.assertEqual(Payment.objects.get().status, Payment.Status.PENDING)
        Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.FAILED)
        calls = len(self.provider.calls)
        self.assertIsNone(pending_approval(order=order))
        self.assertEqual(len(self.provider.calls), calls)

    def test_a_closed_or_processing_payment_has_no_secret(self) -> None:
        for status in (Payment.Status.CANCELED, Payment.Status.PROCESSING):
            with self.subTest(status=status):
                order = make_order()
                self.approval(order)
                self.provider.resumed = CheckoutSession(
                    reference="pi_1",
                    url="",
                    expires_at=None,
                    client_secret="secret",
                    state=CheckoutState(status=status),
                )
                self.assertIsNone(pending_approval(order=order))
                self.assertEqual(Payment.objects.get(order=order).status, status)

    def test_an_unreachable_provider_is_reported(self) -> None:
        order = make_order()
        self.approval(order)
        self.provider.resumed = PaymentProviderError("down")
        with self.assertRaises(PaymentUnavailableError):
            pending_approval(order=order)

    def test_a_provider_without_a_form_has_no_secret(self) -> None:
        order = make_order()
        self.approval(order)
        hosted = SimpleNamespace(name="stripe")
        with patch("payments.services.get_payment_provider", return_value=hosted):
            self.assertIsNone(pending_approval(order=order))


class RefusalCapTests(OnPageTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user = User.objects.create_user("anna", "anna@example.com", "x")

    def accept(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, state=paid_state()
        )

    @override_settings(PAYMENT_REFUSAL_LIMIT=2, PAYMENT_REFUSAL_ALERT=100)
    def test_a_guest_with_an_account_email_does_not_lock_the_account_out(self) -> None:
        self.refuse(make_order())
        self.refuse(make_order())
        with self.assertRaises(PaymentRefusalsExceededError):
            self.pay(make_order(email="Anna@Example.com"))
        self.accept()
        order = make_order(user=self.user)
        self.assertEqual(self.pay(order).payment.status, Payment.Status.PAID)

    @override_settings(PAYMENT_REFUSAL_LIMIT=2, PAYMENT_REFUSAL_ALERT=100)
    def test_an_account_is_capped_by_its_own_refusals_under_any_email(self) -> None:
        self.refuse(make_order(user=self.user))
        self.refuse(make_order(user=self.user, email="other@example.com"))
        with self.assertRaises(PaymentRefusalsExceededError) as raised:
            self.pay(make_order(user=self.user, email="third@example.com"))
        self.assertIn("Try again in 60 minutes", raised.exception.messages[0])
        self.accept()
        self.assertEqual(self.pay(make_order()).payment.status, Payment.Status.PAID)

    @override_settings(PAYMENT_REFUSAL_LIMIT=2, PAYMENT_REFUSAL_ALERT=3)
    def test_an_unknown_token_counts_for_the_alert_and_not_for_the_cap(self) -> None:
        for _ in range(3):
            self.provider.confirmed = PaymentRefusedError(
                reason=TOKEN_REASON, customer_message="Enter them again."
            )
            with self.assertRaises(PaymentDeclinedError):
                self.pay(make_order())
        self.notify_refusals.assert_called_once_with(count=3, minutes=60)

    @override_settings(PAYMENT_REFUSAL_LIMIT=2)
    def test_attempts_still_open_take_a_place_under_the_buyers_lock(self) -> None:
        self.approval(make_order())
        self.approval(make_order())
        with (
            patch("payments.services._lock_until_commit") as lock,
            self.assertRaises(PaymentRefusalsExceededError),
        ):
            self.pay(make_order())
        self.assertEqual(lock.call_args.kwargs["key"], "email:anna@example.com")
        Payment.objects.update(status=Payment.Status.CANCELED)
        self.accept()
        self.assertEqual(self.pay(make_order()).payment.status, Payment.Status.PAID)

    @override_settings(
        PAYMENT_REFUSAL_LIMIT=100,
        PAYMENT_REFUSAL_ALERT=2,
        PAYMENT_REFUSAL_ALERT_COOLDOWN_MINUTES=30,
        STORE_INBOX_EMAIL="store@example.com",
    )
    def test_the_alert_fires_at_the_threshold_and_then_rests(self) -> None:
        alerts = OutboundEmail.objects.filter(template="payments/emails/store_alert")
        self.refuse(make_order(email="a@example.com"))
        self.assertEqual(alerts.count(), 0)
        self.refuse(make_order(email="b@example.com"))
        self.refuse(make_order(email="c@example.com"))
        self.notify_refusals.assert_called_once_with(count=2, minutes=60)
        self.assertEqual(alerts.count(), 1)
        self.assertIn("2 payments declined", alerts.get().subject)
        PaymentEvent.objects.filter(message=REFUSAL_ALERT_NOTE).update(
            created_at=timezone.now() - timedelta(minutes=31)
        )
        self.refuse(make_order(email="d@example.com"))
        self.assertEqual(self.notify_refusals.call_count, 2)
        self.assertEqual(self.notify_refusals.call_args.kwargs["count"], 4)
        self.assertEqual(alerts.count(), 2)

    def test_a_refusal_is_recorded_after_the_cancellation_arrived(self) -> None:
        payment = self.approval(make_order())
        _apply_state(
            payment=payment, state=CheckoutState(status=Payment.Status.CANCELED)
        )
        _apply_state(payment=payment, state=CheckoutState(status=Payment.Status.FAILED))
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.CANCELED)
        refused = CheckoutState(status=Payment.Status.FAILED, reason="card_declined")
        for _ in range(2):
            _apply_state(payment=payment, state=refused)
        payment.refresh_from_db()
        events = PaymentEvent.objects.filter(payment=payment, message="card_declined")
        self.assertEqual(payment.status, Payment.Status.FAILED)
        self.assertEqual(events.count(), 1)
        self.notify.assert_not_called()


def stripe_event(
    event_type: str, data: dict[str, Any], *, event_id: str = "evt_1"
) -> dict[str, Any]:
    return {
        "id": event_id,
        "object": "event",
        "api_version": stripe.api_version,
        "created": 1797500000,
        "livemode": False,
        "pending_webhooks": 1,
        "request": {"id": None, "idempotency_key": None},
        "type": event_type,
        "data": {"object": data},
    }


def intent_object(status: str = "succeeded", **fields: Any) -> dict[str, Any]:
    return {
        "id": "pi_1",
        "object": "payment_intent",
        "amount": 1000,
        "amount_capturable": 0,
        "amount_received": 1000 if status == "succeeded" else 0,
        "capture_method": "automatic_async",
        "client_secret": "pi_1_secret_x",
        "confirmation_method": "automatic",
        "currency": "eur",
        "customer": "cus_1",
        "description": "Order 1",
        "last_payment_error": None,
        "latest_charge": "ch_1",
        "livemode": False,
        "metadata": {"order": "o", "payment": "p", "integration": INTEGRATION},
        "payment_method": "pm_1",
        "payment_method_types": ["card"],
        "status": status,
        **fields,
    }


def charge_object(*, refunded: int) -> dict[str, Any]:
    return {
        "id": "ch_1",
        "object": "charge",
        "amount": 1000,
        "amount_captured": 1000,
        "amount_refunded": refunded,
        "currency": "eur",
        "payment_intent": "pi_1",
        "refunded": refunded == 1000,
        "status": "succeeded",
    }


DECLINED = {
    "type": "card_error",
    "code": "card_declined",
    "decline_code": "insufficient_funds",
    "message": "Your card has insufficient funds.",
}


@override_settings(
    STRIPE_SECRET_KEY="sk_test_x",
    STRIPE_PUBLISHABLE_KEY="pk_test_x",
    STRIPE_WEBHOOK_SECRET="whsec_test",
    SITE_URL="https://shop.example",
    STORE_INBOX_EMAIL="store@example.com",
    PAYMENT_REFUSAL_ALERT=100,
)
class StripeWebhookTestCase(TestCase):
    def setUp(self) -> None:
        self.provider = StripeElementsProvider()
        for target in ("services", "views"):
            patcher = patch(
                f"payments.{target}.get_payment_provider", return_value=self.provider
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        self.notify_problem = self.patched("notify_payment_problem")
        self.notify_unmatched = self.patched("notify_payment_unmatched")
        self.notify_disputed = self.patched("notify_payment_disputed")
        self.enqueue = self.patched("enqueue_on_commit")
        self.order = make_order()
        self.payment = Payment.objects.create(
            order=self.order,
            provider="stripe",
            provider_reference="pi_1",
            currency="EUR",
            amount=TEN,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        self.alerts = OutboundEmail.objects.filter(
            template="payments/emails/payment_alert"
        )

    def patched(self, name: str) -> MagicMock:
        patcher = patch(f"payments.services.{name}")
        self.addCleanup(patcher.stop)
        return patcher.start()

    def deliver(self, event_type: str, data: dict[str, Any], event_id: str) -> None:
        event = WebhookEvent.objects.create(
            provider="stripe",
            event_id=event_id,
            event_type=event_type,
            payload=stripe_event(event_type, data, event_id=event_id),
        )
        process_webhook_event(event=event)
        event.refresh_from_db()
        self.assertIsNotNone(event.processed_at)

    def succeed(self, event_id: str = "evt_paid", **fields: Any) -> None:
        self.deliver(
            "payment_intent.succeeded", intent_object(**fields), event_id=event_id
        )

    def reload(self) -> None:
        self.payment.refresh_from_db()
        self.order.refresh_from_db()

    def kinds(self) -> list[str]:
        events = PaymentEvent.objects.filter(payment=self.payment)
        return list(events.values_list("kind", flat=True))


class WebhookEndpointTests(StripeWebhookTestCase):
    def post(self, body: bytes, *, signature: str | None) -> int:
        headers = {"Stripe-Signature": signature} if signature else {}
        response = self.client.post(
            "/payments/webhook/",
            data=body,
            content_type="application/json",
            headers=headers,
        )
        return response.status_code

    def sign(self, body: bytes, *, secret: str = "whsec_test") -> str:
        stamp = int(time.time())
        signed = f"{stamp}.".encode() + body
        digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        return f"t={stamp},v1={digest}"

    def test_a_bad_or_missing_signature_is_refused_and_stores_nothing(self) -> None:
        body = json.dumps(stripe_event("payment_intent.succeeded", intent_object()))
        payload = body.encode()
        for signature in (None, "t=1,v1=abc", self.sign(payload, secret="whsec_no")):
            with self.subTest(signature=signature):
                self.assertEqual(self.post(payload, signature=signature), 400)
        self.assertEqual(self.post(b"{}", signature=self.sign(payload)), 400)
        self.assertFalse(WebhookEvent.objects.exists())
        self.enqueue.assert_not_called()

    def test_a_valid_event_is_stored_once_and_not_processed_twice(self) -> None:
        body = json.dumps(stripe_event("payment_intent.succeeded", intent_object()))
        payload = body.encode()
        self.assertEqual(self.post(payload, signature=self.sign(payload)), 200)
        self.assertEqual(self.post(payload, signature=self.sign(payload)), 200)
        event = WebhookEvent.objects.get()
        self.assertEqual(event.event_id, "evt_1")
        self.assertEqual(event.event_type, "payment_intent.succeeded")
        self.assertEqual(self.enqueue.call_count, 2)
        for _ in range(2):
            process_webhook_event(event=event)
        self.reload()
        self.assertEqual(self.kinds(), ["paid"])
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.enqueue.reset_mock()
        self.assertEqual(self.post(payload, signature=self.sign(payload)), 200)
        self.enqueue.assert_not_called()
        self.assertEqual(WebhookEvent.objects.count(), 1)


class IntentWebhookTests(StripeWebhookTestCase):
    def test_a_paid_intent_marks_the_order_paid_and_later_events_change_nothing(
        self,
    ) -> None:
        self.succeed()
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.PAID)
        self.assertEqual(self.payment.paid_amount, TEN)
        self.assertEqual(self.payment.provider_data["payment_intent"], "pi_1")
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.succeed(event_id="evt_again")
        self.deliver("payment_intent.canceled", intent_object("canceled"), "evt_c")
        self.deliver(
            "payment_intent.payment_failed",
            intent_object("requires_payment_method", last_payment_error=DECLINED),
            "evt_f",
        )
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.PAID)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.kinds(), ["paid"])
        self.notify_problem.assert_not_called()

    def test_a_failed_payment_that_is_paid_after_all_still_counts(self) -> None:
        self.deliver(
            "payment_intent.payment_failed",
            intent_object("requires_payment_method", last_payment_error=DECLINED),
            "evt_f",
        )
        self.succeed()
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.PAID)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)

    def test_a_refusal_in_the_browser_fails_the_payment_and_closes_it(self) -> None:
        self.deliver(
            "payment_intent.payment_failed",
            intent_object("requires_payment_method", last_payment_error=DECLINED),
            "evt_f",
        )
        self.reload()
        event = PaymentEvent.objects.get(payment=self.payment)
        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.assertEqual(event.kind, PaymentEvent.Kind.FAILED)
        self.assertEqual(event.message, "insufficient_funds")
        self.notify_problem.assert_not_called()
        self.enqueue.assert_called_once_with(
            close_refused_payment_task, payment_id=self.payment.pk
        )

    def test_a_refusal_while_processing_alerts_the_store(self) -> None:
        self.deliver("payment_intent.processing", intent_object("processing"), "evt_p")
        self.deliver(
            "payment_intent.payment_failed",
            intent_object("requires_payment_method", last_payment_error=DECLINED),
            "evt_f",
        )
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.FAILED)
        self.notify_problem.assert_called_once()

    def test_closing_a_refused_payment_cancels_it_or_finds_it_paid(self) -> None:
        intents = MagicMock()
        self.provider._client = MagicMock()
        self.provider._client.v1.payment_intents = intents
        intents.cancel.return_value = stripe_object(intent_object("canceled"))
        self.assertIs(close_refused_payment(payment=self.payment), self.payment)
        intents.cancel.assert_not_called()
        Payment.objects.filter(pk=self.payment.pk).update(status=Payment.Status.FAILED)
        self.reload()
        closed = close_refused_payment(payment=self.payment)
        intents.cancel.assert_called_once_with("pi_1")
        self.assertEqual(closed.status, Payment.Status.FAILED)
        intents.cancel.side_effect = stripe.InvalidRequestError("paid", param=None)
        intents.retrieve.return_value = stripe_object(intent_object())
        self.assertEqual(
            close_refused_payment(payment=closed).status, Payment.Status.PAID
        )
        self.reload()
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)

    def test_a_paid_intent_the_store_does_not_have_alerts_the_store(self) -> None:
        self.succeed(id="pi_unknown")
        self.reload()
        alert = OutboundEmail.objects.get(template="payments/emails/store_alert")
        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.UNPAID)
        self.notify_unmatched.assert_called_once()
        self.assertEqual(
            self.notify_unmatched.call_args.kwargs["reference"], "pi_unknown"
        )
        self.assertIn("pi_unknown", alert.subject)
        self.deliver(
            "payment_intent.canceled", intent_object("canceled", id="pi_no"), "evt_c"
        )
        self.notify_unmatched.assert_called_once()

    def test_an_intent_of_another_integration_is_left_alone(self) -> None:
        self.succeed(metadata={"order": "o", "payment": "p"})
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.PENDING)
        self.notify_unmatched.assert_not_called()

    def test_a_wrong_amount_or_currency_is_partly_paid_and_alerts(self) -> None:
        for fields in ({"amount_received": 900}, {"currency": "usd"}):
            with self.subTest(fields=fields):
                self.notify_problem.reset_mock()
                Payment.objects.filter(pk=self.payment.pk).update(
                    status=Payment.Status.PENDING
                )
                emails = self.alerts.count()
                self.succeed(event_id=f"evt_{len(fields)}_{emails}", **fields)
                self.reload()
                self.assertEqual(self.payment.status, Payment.Status.PARTIALLY_PAID)
                self.assertEqual(self.order.payment_status, Order.PaymentStatus.UNPAID)
                self.assertIsNone(self.payment.completed_at)
                self.notify_problem.assert_called_once()
                self.assertEqual(self.alerts.count(), emails + 1)
                self.assertIn(
                    "not paid its total",
                    self.alerts.values_list("subject", flat=True).first() or "",
                )

    def test_money_for_a_canceled_order_stays_paid_and_alerts(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.CANCELED)
        self.succeed()
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.PAID)
        self.assertEqual(self.order.status, Order.Status.CANCELED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.UNPAID)
        self.notify_problem.assert_called_once_with(payment=self.payment)
        self.assertIn("after it was canceled", self.alerts.get().subject)


class SecondPaymentTests(StripeWebhookTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.succeed()
        self.second = Payment.objects.create(
            order=self.order,
            provider="stripe",
            provider_reference="pi_2",
            currency="EUR",
            amount=TEN,
        )

    def needing_refund(self) -> list[Payment]:
        request = RequestFactory().get("/")
        listed = NeedsRefundFilter(
            request,
            {"needs_refund": ["yes"]},
            Payment,
            PaymentAdmin(Payment, admin.site),
        )
        return list(listed.queryset(request, Payment.objects.all()))

    def test_a_second_payment_of_a_paid_order_alerts_and_is_listed(self) -> None:
        self.assertEqual(self.needing_refund(), [])
        self.succeed(event_id="evt_2", id="pi_2")
        self.second.refresh_from_db()
        self.reload()
        self.assertEqual(self.second.status, Payment.Status.PAID)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.notify_problem.assert_called_once_with(
            payment=self.second, problem="duplicate"
        )
        self.assertIn("paid twice", self.alerts.get().subject)
        self.assertEqual(self.needing_refund(), [self.second])

    def test_refunding_the_second_payment_leaves_the_order_paid(self) -> None:
        self.succeed(event_id="evt_2", id="pi_2")
        charge = {**charge_object(refunded=1000), "payment_intent": "pi_2"}
        self.deliver("charge.refunded", charge, "evt_r")
        self.second.refresh_from_db()
        self.reload()
        self.assertEqual(self.second.status, Payment.Status.REFUNDED)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.needing_refund(), [])

    def test_a_refunded_order_is_not_turned_back_into_paid(self) -> None:
        for status in (
            Order.PaymentStatus.REFUNDED,
            Order.PaymentStatus.PARTIALLY_REFUNDED,
        ):
            with self.subTest(status=status):
                Order.objects.filter(pk=self.order.pk).update(payment_status=status)
                Payment.objects.filter(pk=self.second.pk).update(
                    status=Payment.Status.PENDING
                )
                self.notify_problem.reset_mock()
                self.succeed(event_id=f"evt_{status}", id="pi_2")
                self.reload()
                self.assertEqual(self.order.payment_status, status)
                self.notify_problem.assert_called_once_with(
                    payment=self.second, problem="duplicate"
                )


class ChargeWebhookTests(StripeWebhookTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.succeed()
        self.notify_problem.reset_mock()

    def refunds(self) -> list[Decimal]:
        events = PaymentEvent.objects.filter(
            payment=self.payment, kind=PaymentEvent.Kind.REFUNDED
        )
        return list(events.values_list("amount", flat=True))

    def test_refunds_of_a_card_form_payment_add_up_and_apply_once(self) -> None:
        self.assertNotEqual(self.payment.provider_reference, "ch_1")
        self.deliver("charge.refunded", charge_object(refunded=400), "evt_r1")
        self.deliver("charge.refunded", charge_object(refunded=400), "evt_r1b")
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.PARTIALLY_REFUNDED)
        self.assertEqual(self.payment.refunded_amount, Decimal("4.00"))
        self.assertEqual(
            self.order.payment_status, Order.PaymentStatus.PARTIALLY_REFUNDED
        )
        self.deliver("charge.refunded", charge_object(refunded=1000), "evt_r2")
        self.deliver("charge.refunded", charge_object(refunded=1000), "evt_r2b")
        self.deliver("charge.refunded", charge_object(refunded=400), "evt_r1c")
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.REFUNDED)
        self.assertEqual(self.payment.refunded_amount, TEN)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.REFUNDED)
        self.assertEqual(self.refunds(), [Decimal("4.00"), Decimal("6.00")])
        self.assertEqual(self.notify_problem.call_count, 2)

    def test_a_lost_dispute_becomes_a_full_refund(self) -> None:
        dispute = {
            "id": "dp_1",
            "object": "dispute",
            "amount": 1000,
            "charge": "ch_1",
            "currency": "eur",
            "payment_intent": "pi_1",
            "reason": "fraudulent",
            "status": "needs_response",
        }
        self.deliver("charge.dispute.created", dispute, "evt_d1")
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.PAID)
        self.deliver("charge.dispute.closed", {**dispute, "status": "lost"}, "evt_d2")
        self.reload()
        self.assertEqual(self.payment.status, Payment.Status.REFUNDED)
        self.assertEqual(self.payment.refunded_amount, TEN)
        self.assertEqual(self.order.payment_status, Order.PaymentStatus.REFUNDED)
        self.assertEqual(self.notify_disputed.call_count, 2)
        self.assertEqual(self.alerts.count(), 2)

    def test_a_refund_that_fails_is_noted_and_alerts_once(self) -> None:
        refund = {
            "id": "re_1",
            "object": "refund",
            "amount": 1000,
            "charge": "ch_1",
            "currency": "eur",
            "failure_reason": "expired_or_canceled_card",
            "payment_intent": "pi_1",
            "status": "pending",
        }
        self.deliver("charge.refunded", charge_object(refunded=1000), "evt_r")
        self.notify_problem.reset_mock()
        self.deliver("charge.refund.updated", refund, "evt_u")
        self.notify_problem.assert_not_called()
        failed = {**refund, "status": "failed"}
        self.deliver("refund.failed", failed, "evt_f1")
        self.deliver("charge.refund.updated", failed, "evt_f2")
        self.reload()
        note = PaymentEvent.objects.get(
            payment=self.payment, kind=PaymentEvent.Kind.NOTE
        )
        self.assertEqual(note.provider_reference, "re_1")
        self.assertEqual(note.message, "Refund failed: expired_or_canceled_card")
        self.assertEqual(self.payment.status, Payment.Status.REFUNDED)
        self.notify_problem.assert_called_once_with(
            payment=self.payment, problem="refund_failed"
        )
        self.assertIn("Refund failed", self.alerts.get().subject)


class CheckoutContentsTests(TestCase):
    def test_lines_that_do_not_add_up_become_one_plain_item(self) -> None:
        order = make_order(total=99)
        contents = _checkout_contents(order=order)
        self.assertEqual(
            contents.items,
            [CheckoutItem(name=f"Order {order}", unit_amount=Decimal(99), quantity=1)],
        )
        self.assertIsNone(contents.delivery)
        self.assertIsNone(contents.min_delivery_days)


class WebhookRetentionTests(TestCase):
    @override_settings(WEBHOOK_PAYLOAD_RETENTION_DAYS=30)
    def test_only_processed_events_lose_their_payload(self) -> None:
        old = timezone.now() - timedelta(days=31)
        for event_id, processed in (("evt_done", old), ("evt_failed", None)):
            WebhookEvent.objects.create(
                provider="stripe",
                event_id=event_id,
                payload={"type": "x"},
                processed_at=processed,
            )
        WebhookEvent.objects.update(received_at=old)
        self.assertEqual(strip_old_webhook_payloads(), 1)
        self.assertEqual(WebhookEvent.objects.get(event_id="evt_done").payload, {})
        self.assertEqual(
            WebhookEvent.objects.get(event_id="evt_failed").payload, {"type": "x"}
        )


@override_settings(
    STRIPE_SECRET_KEY="sk_test_x",
    STRIPE_PUBLISHABLE_KEY="pk_test_x",
    SITE_URL="https://shop.example",
)
class StripeElementsHardeningTests(SimpleTestCase):
    def setUp(self) -> None:
        self.provider = StripeElementsProvider()
        self.client_mock = MagicMock()
        self.provider._client = self.client_mock
        self.intents = self.client_mock.v1.payment_intents
        self.payment = Payment(
            provider="stripe",
            provider_reference="pi_1",
            currency="EUR",
            amount=TEN,
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def confirm(self) -> CheckoutSession:
        return self.provider.confirm_checkout(
            payment=self.payment, confirmation="ctoken_1", return_url=RETURN_URL
        )

    def test_the_publishable_key_must_be_a_publishable_key(self) -> None:
        for key in ("", "sk_test_x", "rk_live_x"):
            with (
                self.subTest(key=key),
                override_settings(STRIPE_PUBLISHABLE_KEY=key),
                self.assertRaises(ImproperlyConfigured),
            ):
                StripeElementsProvider()

    def test_stripe_js_is_of_the_api_versions_release(self) -> None:
        release = STRIPE_JS.split("/")[-2]
        self.assertTrue(stripe.api_version.endswith(f".{release}"))

    def test_only_a_card_errors_wording_reaches_the_customer(self) -> None:
        errors = (
            ({**DECLINED}, "Your card has insufficient funds."),
            ({"type": "api_error", "message": "Internal detail."}, REFUSED_MESSAGE),
            (
                {"type": "invalid_request_error", "message": "No such x."},
                REFUSED_MESSAGE,
            ),
        )
        for error, shown in errors:
            with self.subTest(error=error["type"]):
                self.intents.confirm.return_value = stripe_object(
                    intent("requires_payment_method", last_payment_error=error)
                )
                with self.assertRaises(PaymentRefusedError) as raised:
                    self.confirm()
                self.assertEqual(raised.exception.customer_message, shown)

    def test_a_cancellation_that_fails_is_logged_with_the_payments_token(self) -> None:
        self.intents.confirm.side_effect = stripe.CardError(
            "Declined.", param=None, code="card_declined"
        )
        self.intents.cancel.side_effect = stripe.APIConnectionError("down")
        with (
            self.assertLogs("payments.providers.stripe_elements", "WARNING") as logs,
            self.assertRaises(PaymentRefusedError),
        ):
            self.confirm()
        self.assertIn(str(self.payment.token), logs.output[0])

    def test_resuming_reads_the_intent_and_gives_the_secret_while_it_waits(
        self,
    ) -> None:
        self.assertIsInstance(self.provider, ResumablePaymentProvider)
        self.intents.retrieve.return_value = stripe_object(intent("requires_action"))
        session = self.provider.resume_checkout(payment=self.payment)
        self.assertEqual(session.client_secret, "pi_1_secret_x")
        self.assertEqual(session.state, CheckoutState(status=Payment.Status.PENDING))
        failed = intent("requires_payment_method", last_payment_error=DECLINED)
        self.intents.retrieve.return_value = stripe_object(failed)
        session = self.provider.resume_checkout(payment=self.payment)
        self.assertEqual(session.client_secret, "")
        self.intents.retrieve.return_value = stripe_object(intent("succeeded"))
        session = self.provider.resume_checkout(payment=self.payment)
        self.assertEqual(session.client_secret, "")
        self.assertEqual(session.state, _intent_state(intent=intent("succeeded")))
        self.intents.cancel.assert_not_called()

    def test_a_failed_intent_event_is_a_refusal_with_its_reason(self) -> None:
        failed = intent_object("requires_payment_method", last_payment_error=DECLINED)
        update = self.provider.checkout_update(
            payload=stripe_event("payment_intent.payment_failed", failed)
        )
        state = CheckoutState(status=Payment.Status.FAILED, reason="insufficient_funds")
        self.assertEqual(update, CheckoutUpdate(reference="pi_1", state=state))
        hosted = {**failed, "metadata": {}}
        self.assertIsNone(
            self.provider.checkout_update(
                payload=stripe_event("payment_intent.payment_failed", hosted)
            )
        )

    def test_calls_a_customer_waits_for_are_short_and_not_repeated(self) -> None:
        provider = StripeElementsProvider()
        patient = provider._client._requestor
        waiting = provider._waiting_client._requestor
        self.assertIs(provider._api, provider._client)
        with customer_waiting():
            self.assertIs(provider._api, provider._waiting_client)
        self.assertIs(provider._api, provider._client)
        self.assertEqual(patient._options.max_network_retries, 1)
        self.assertEqual(waiting._options.max_network_retries, 0)
        timeout = vars(waiting._client)["_timeout"]
        self.assertEqual(timeout, (2, 9))
        self.assertLess(5 * sum(timeout), 60)


class PaymentCheckTests(SimpleTestCase):
    ELEMENTS = "payments.providers.stripe_elements.StripeElementsProvider"
    HOSTED = "payments.providers.stripe.StripeProvider"
    DUMMY = "payments.providers.dummy.DummyProvider"

    def ids(self, **settings: Any) -> list[str | None]:
        values = {
            "PAYMENT_PROVIDER": self.ELEMENTS,
            "STRIPE_SECRET_KEY": "rk_live_x",
            "STRIPE_PUBLISHABLE_KEY": "pk_live_x",
            "STRIPE_WEBHOOK_SECRET": "whsec_x",
            "DEBUG": False,
            **settings,
        }
        with override_settings(**values):
            return [
                error.id for error in check_payment_provider() + check_stripe_keys()
            ]

    def test_a_complete_configuration_passes(self) -> None:
        self.assertEqual(self.ids(), [])
        self.assertEqual(
            self.ids(PAYMENT_PROVIDER=self.HOSTED, STRIPE_PUBLISHABLE_KEY=""), []
        )
        self.assertEqual(self.ids(PAYMENT_PROVIDER=self.DUMMY, DEBUG=True), [])

    def test_each_missing_or_wrong_key_is_named(self) -> None:
        self.assertEqual(self.ids(STRIPE_SECRET_KEY=""), ["payments.E002"])
        self.assertEqual(self.ids(STRIPE_WEBHOOK_SECRET=""), ["payments.E003"])
        self.assertEqual(self.ids(STRIPE_PUBLISHABLE_KEY=""), ["payments.E004"])
        self.assertEqual(
            self.ids(STRIPE_PUBLISHABLE_KEY="sk_live_x"), ["payments.E004"]
        )

    def test_a_development_provider_is_refused_outside_debug(self) -> None:
        self.assertEqual(self.ids(PAYMENT_PROVIDER=self.DUMMY), ["payments.E001"])
        with override_settings(DEBUG=False), self.assertRaises(ImproperlyConfigured):
            DummyProvider()
        with override_settings(DEBUG=True):
            self.assertEqual(DummyProvider().name, "dummy")

    def test_a_currency_that_does_not_count_in_hundredths_is_refused(self) -> None:
        self.assertEqual(two_decimal_currency("EUR"), "EUR")
        for code in ("JPY", "jpy", "KWD", "ISK"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                two_decimal_currency(code)
