import json
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cart.models import Cart, CartLine
from cart.session import SESSION_KEY
from catalog.models import Product, ProductType, ProductVariant
from checkout.views import ORDER_SESSION_KEY
from common.testing import page_settings
from orders.models import Order
from payments.models import Customer, Payment
from payments.providers.base import (
    CheckoutSession,
    CheckoutState,
    PaymentForm,
    PaymentProviderError,
    PaymentRefusedError,
)
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier, SupplierStock

CHECKOUT = reverse("checkout:checkout")
FRAGMENT = {"HX-Request-Type": "partial"}
TOTAL = 12500
DETAILS = {
    "email": "anna@example.com",
    "shipping_country": "NL",
    "shipping_first_name": "Anna",
    "shipping_last_name": "Visser",
    "shipping_address": "Herengracht 1",
    "shipping_postcode": "1015 BA",
    "shipping_city": "Amsterdam",
    "phone": "+31 20 555 0100",
    "billing_same": "on",
}


def paid_state() -> CheckoutState:
    return CheckoutState(
        status=Payment.Status.PAID,
        amount=Decimal("125.00"),
        currency="EUR",
        payment_reference="pi_1",
    )


class OnPageProvider:
    name = "stripe"

    def __init__(self) -> None:
        self.confirmed: CheckoutSession | Exception = CheckoutSession(
            reference="pi_1", url="", expires_at=None, state=paid_state()
        )
        self.closed: CheckoutState | Exception = CheckoutState(
            status=Payment.Status.CANCELED
        )
        self.opened = 0

    def payment_form(self) -> PaymentForm:
        return PaymentForm(script="https://js.example/pay.js", publishable_key="pk_x")

    def save_customer(self, *, customer: Customer) -> str:
        return "cus_1"

    def start_checkout(self, **kwargs: Any) -> CheckoutSession:
        raise AssertionError("The hosted page must not be opened.")

    def open_checkout(self, *, payment: Payment, customer: Customer) -> CheckoutSession:
        self.opened += 1
        return CheckoutSession(
            reference=f"pi_{self.opened}",
            url="",
            expires_at=timezone.now() + timedelta(hours=1),
        )

    def confirm_checkout(self, **kwargs: Any) -> CheckoutSession:
        if isinstance(self.confirmed, Exception):
            raise self.confirmed
        return self.confirmed

    def get_checkout(self, *, payment: Payment) -> CheckoutState:
        return self.expire_checkout(payment=payment)

    def expire_checkout(self, *, payment: Payment) -> CheckoutState:
        if isinstance(self.closed, Exception):
            raise self.closed
        return self.closed

    def parse_webhook(self, **kwargs: Any) -> None:
        raise AssertionError

    def checkout_update(self, *, payload: Any) -> None:
        return None

    def charge_update(self, *, payload: Any) -> None:
        return None

    def offered_payment_methods(self) -> frozenset[str]:
        return frozenset({"card"})


class HostedProvider:
    name = "stripe"

    def save_customer(self, *, customer: Customer) -> str:
        return "cus_1"

    def start_checkout(self, **kwargs: Any) -> CheckoutSession:
        return CheckoutSession(
            reference="cs_1",
            url="https://pay.example/cs_1",
            expires_at=timezone.now() + timedelta(hours=1),
        )


@page_settings
@override_settings(SITE_URL="https://shop.example", STORE_CURRENCY="EUR")
class CheckoutTestCase(TestCase):
    provider: Any

    def setUp(self) -> None:
        for target in ("payments.services", "payments.selectors"):
            patcher = patch(
                f"{target}.get_payment_provider", return_value=self.provider
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        for target in (
            "payments.services.notify_payment_problem",
            "checkout.views.queue_order_placed",
        ):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        supplier = Supplier.objects.create(
            name="Foundry", slug="foundry", code="F", country="NL"
        )
        product = Product.objects.create(
            name="Heron",
            slug="heron",
            is_published=True,
            product_type=ProductType.objects.create(name="T", slug="t"),
        )
        variant = ProductVariant.objects.create(
            product=product,
            sku="HERON",
            is_default=True,
            price=Decimal("120.00"),
            weight_grams=2000,
        )
        SupplierStock.objects.create(supplier=supplier, variant=variant, quantity=3)
        method = ShippingMethod.objects.create(supplier=supplier, name="Parcel")
        ShippingRate.objects.create(
            method=method,
            country="NL",
            max_weight_grams=30_000,
            cost_price=4,
            price=5,
            min_delivery_days=2,
            max_delivery_days=4,
        )
        self.cart = Cart.objects.create()
        CartLine.objects.create(cart=self.cart, variant=variant, quantity=1)
        session = self.client.session
        session[SESSION_KEY] = str(self.cart.token)
        session.save()
        self.client.get(CHECKOUT, {"shipping_country": "NL"}, headers=FRAGMENT)

    def post(self, **fields: object) -> Any:
        return self.client.post(CHECKOUT, {**DETAILS, **fields}, headers=FRAGMENT)


class OnPageCheckoutTests(CheckoutTestCase):
    def setUp(self) -> None:
        self.provider = OnPageProvider()
        super().setUp()

    def pay(self, **fields: object) -> Any:
        return self.post(
            **{"confirmation_token": "ctoken_1", "payment_amount": TOTAL, **fields}
        )

    def test_the_page_shows_the_payment_form_and_what_is_charged(self) -> None:
        page = self.client.get(CHECKOUT)
        self.assertContains(page, 'data-payment-key="pk_x"')
        self.assertContains(page, 'src="https://js.example/pay.js"')
        self.assertContains(page, f'value="{TOTAL}"')
        self.assertContains(page, "125.00 EUR")
        self.assertContains(page, "obligation to pay")
        self.assertNotContains(page, "Continue to payment")
        refresh = self.client.get(
            CHECKOUT, {"shipping_country": "NL"}, headers=FRAGMENT
        )
        self.assertContains(refresh, f'value="{TOTAL}"')
        self.assertNotContains(refresh, "data-payment-key")

    def test_a_paid_order_goes_to_the_thank_you_page(self) -> None:
        response = self.pay()
        order = Order.objects.get()
        self.assertEqual(
            response["HX-Redirect"], reverse("checkout:thank-you", args=[order.token])
        )
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertFalse(Cart.objects.exists())

    def test_an_approval_hands_the_secret_to_the_page(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        response = self.pay()
        order = Order.objects.get()
        detail = json.loads(response["HX-Trigger"])["payment:action"]
        self.assertEqual(response["HX-Reswap"], "none")
        self.assertEqual(response.content, b"")
        self.assertEqual(detail["secret"], "pi_1_secret_x")
        self.assertEqual(
            detail["done"], reverse("checkout:thank-you", args=[order.token])
        )
        self.assertEqual(detail["failed"], CHECKOUT)
        self.assertEqual(self.client.session[ORDER_SESSION_KEY], str(order.token))

    def test_an_approval_that_failed_gives_the_cart_back_on_return(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        self.pay()
        page = self.client.get(CHECKOUT)
        self.assertContains(page, "Payment wasn't completed.")
        self.assertContains(page, 'value="Herengracht 1"')
        self.assertEqual(Payment.objects.get().status, Payment.Status.CANCELED)
        self.assertEqual(Order.objects.get().status, Order.Status.CANCELED)
        self.assertEqual(CartLine.objects.count(), 1)

    def test_a_declined_card_gives_the_cart_back_with_the_reason(self) -> None:
        self.provider.confirmed = PaymentRefusedError(
            reason="card_declined", customer_message="Your card was declined."
        )
        response = self.pay()
        self.assertContains(
            response, "Your card was declined. Nothing has been charged."
        )
        self.assertContains(response, 'value="Herengracht 1"')
        self.assertIn("cart:change", response["HX-Trigger"])
        self.assertEqual(Order.objects.get().status, Order.Status.CANCELED)
        self.assertEqual(CartLine.objects.count(), 1)
        self.assertNotIn(ORDER_SESSION_KEY, self.client.session)
        self.provider.confirmed = CheckoutSession(
            reference="pi_2", url="", expires_at=None, state=paid_state()
        )
        self.assertIn("HX-Redirect", self.pay().headers)
        self.assertEqual(
            Order.objects.filter(payment_status=Order.PaymentStatus.PAID).count(), 1
        )

    def test_a_stale_total_is_refused_and_shown_again(self) -> None:
        response = self.pay(payment_amount=TOTAL - 500)
        self.assertContains(response, "Your total changed")
        self.assertContains(response, f'value="{TOTAL}"')
        self.assertFalse(Payment.objects.exists())
        self.assertEqual(CartLine.objects.count(), 1)

    def test_a_post_without_payment_details_places_nothing(self) -> None:
        for fields in ({"confirmation_token": ""}, {"payment_amount": ""}):
            with self.subTest(fields=fields):
                response = self.pay(**fields)
                self.assertContains(response, "read your payment details")
                self.assertFalse(Order.objects.exists())

    def test_an_unknown_outcome_never_reopens_a_paid_order(self) -> None:
        self.provider.confirmed = PaymentProviderError("timeout")
        self.provider.closed = paid_state()
        with patch("checkout.views.queue_order_placed") as placed:
            response = self.pay()
        order = Order.objects.get()
        placed.assert_called_once_with(order=order)
        self.assertEqual(
            response["HX-Redirect"], reverse("checkout:thank-you", args=[order.token])
        )
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertFalse(Cart.objects.exists())

    def test_an_unknown_outcome_keeps_the_order_while_unreachable(self) -> None:
        self.provider.confirmed = PaymentProviderError("timeout")
        self.provider.closed = PaymentProviderError("down")
        with patch("checkout.views.queue_order_placed") as placed:
            response = self.pay()
        order = Order.objects.get()
        placed.assert_called_once_with(order=order)
        self.assertEqual(response["HX-Redirect"], CHECKOUT)
        self.assertEqual(order.status, Order.Status.UNCONFIRMED)
        self.assertEqual(self.client.session[ORDER_SESSION_KEY], str(order.token))
        self.assertContains(self.client.get(CHECKOUT), "check your payment just now")
        self.provider.closed = CheckoutState(status=Payment.Status.CANCELED)
        self.assertContains(self.client.get(CHECKOUT), 'value="Herengracht 1"')
        self.assertEqual(CartLine.objects.count(), 1)

    def test_an_unreachable_provider_gives_the_cart_back(self) -> None:
        self.provider.confirmed = PaymentProviderError("timeout")
        response = self.pay()
        self.assertContains(response, "take your payment just now")
        self.assertEqual(Payment.objects.get().status, Payment.Status.CANCELED)
        self.assertEqual(CartLine.objects.count(), 1)

    def test_a_second_post_while_an_order_waits_goes_back_to_checkout(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        self.pay()
        self.assertEqual(self.pay()["HX-Redirect"], CHECKOUT)
        self.assertEqual(Order.objects.count(), 1)

    def test_a_failed_return_from_the_bank_leaves_the_thank_you_page(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        self.pay()
        url = reverse("checkout:thank-you", args=[Order.objects.get().token])
        returned = self.client.get(
            url, {"payment_intent": "pi_1", "payment_intent_client_secret": "s"}
        )
        self.assertRedirects(returned, url, fetch_redirect_response=False)
        self.assertRedirects(
            self.client.get(url), CHECKOUT, fetch_redirect_response=False
        )
        self.assertContains(self.client.get(CHECKOUT), "Payment wasn't completed.")
        self.assertEqual(CartLine.objects.count(), 1)

    def test_a_paid_return_from_the_bank_shows_the_thank_you_page(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        self.pay()
        self.provider.closed = paid_state()
        order = Order.objects.get()
        page = self.client.get(reverse("checkout:thank-you", args=[order.token]))
        order.refresh_from_db()
        self.assertEqual(page.status_code, 200)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertNotIn(ORDER_SESSION_KEY, self.client.session)


class HostedCheckoutTests(CheckoutTestCase):
    def setUp(self) -> None:
        self.provider = HostedProvider()
        super().setUp()

    def test_the_page_has_no_payment_form(self) -> None:
        page = self.client.get(CHECKOUT)
        self.assertContains(page, "Continue to payment")
        self.assertContains(page, "Stripe's secure page")
        self.assertNotContains(page, "data-payment")
        self.assertNotContains(page, "payment_amount")

    def test_placing_redirects_to_the_hosted_page(self) -> None:
        response = self.post()
        payment = Payment.objects.get()
        self.assertEqual(response["HX-Redirect"], "https://pay.example/cs_1")
        self.assertEqual(payment.status, Payment.Status.PENDING)
        self.assertEqual(payment.provider_reference, "cs_1")
