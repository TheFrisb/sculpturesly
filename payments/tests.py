from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import stripe
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from orders.models import Order
from payments.exceptions import (
    PaymentAmountChangedError,
    PaymentDeclinedError,
    PaymentRefusalsExceededError,
    PaymentUnavailableError,
)
from payments.models import Customer, Payment, PaymentEvent, WebhookEvent
from payments.providers.base import (
    CheckoutSession,
    CheckoutState,
    CheckoutUpdate,
    OnPagePaymentProvider,
    PaymentForm,
    PaymentProviderError,
    PaymentRefusedError,
)
from payments.providers.stripe import StripeProvider
from payments.providers.stripe_elements import (
    INTEGRATION,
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
    _apply_state,
    close_order_payment,
    pay_order,
    process_webhook_event,
    sync_due_payments,
)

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
