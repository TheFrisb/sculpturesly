import json
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts.models import User
from cart.exceptions import CartGoneError
from cart.models import Cart, CartLine
from cart.session import SESSION_KEY
from catalog.models import Product, ProductImage, ProductType, ProductVariant
from checkout.views import ORDER_SESSION_KEY, SYNC_SESSION_KEY
from common.testing import page_settings
from discounts.models import Voucher
from orders.models import Order
from payments.exceptions import PaymentUnavailableError
from payments.models import Customer, Payment
from payments.providers.base import (
    CheckoutContents,
    CheckoutSession,
    CheckoutState,
    PaymentForm,
    PaymentProviderError,
    PaymentRefusedError,
)
from payments.services import LINE_PHOTO
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier, SupplierStock

CHECKOUT = reverse("checkout:checkout")
CANCEL = reverse("checkout:cancel")
FAILED = f"{CHECKOUT}?approval=failed"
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


def photo() -> ContentFile:
    content = BytesIO()
    Image.new("RGB", (8, 10), "gray").save(content, "PNG")
    return ContentFile(content.getvalue(), name="heron.png")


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
        self.resumed = CheckoutSession(reference="pi_1", url="", expires_at=None)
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

    def resume_checkout(self, *, payment: Payment) -> CheckoutSession:
        return self.resumed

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

    def __init__(self) -> None:
        self.contents: CheckoutContents | None = None

    def save_customer(self, *, customer: Customer) -> str:
        return "cus_1"

    def start_checkout(
        self, *, contents: CheckoutContents, **kwargs: Any
    ) -> CheckoutSession:
        self.contents = contents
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
        self.product = Product.objects.create(
            name="Heron",
            slug="heron",
            is_published=True,
            product_type=ProductType.objects.create(name="T", slug="t"),
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku="HERON",
            is_default=True,
            price=Decimal("120.00"),
            weight_grams=2000,
        )
        SupplierStock.objects.create(
            supplier=supplier, variant=self.variant, quantity=3
        )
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
        self.cart = self.fill_cart()
        self.client.get(CHECKOUT, {"shipping_country": "NL"}, headers=FRAGMENT)

    def fill_cart(self) -> Cart:
        cart = Cart.objects.create()
        CartLine.objects.create(cart=cart, variant=self.variant, quantity=1)
        session = self.client.session
        session[SESSION_KEY] = str(cart.token)
        session.save()
        return cart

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
        self.assertContains(page, 'href="https://js.example/pay.js"')
        self.assertContains(page, 'data-payment-script="https://js.example/pay.js"')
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
        self.assertEqual(detail["failed"], FAILED)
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
        self.assertIn("cart:change", response["HX-Trigger"])
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.provider.opened, 0)
        self.assertEqual(CartLine.objects.count(), 1)

    def test_a_zero_amount_for_a_cart_that_costs_places_nothing(self) -> None:
        response = self.pay(confirmation_token="", payment_amount=0)
        self.assertContains(response, "Your total changed")
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.provider.opened, 0)

    def test_stock_gone_since_the_page_opened_creates_no_payment(self) -> None:
        SupplierStock.objects.update(quantity=0)
        response = self.pay()
        self.assertContains(response, "no longer available in that number")
        self.assertFalse(Payment.objects.exists())
        self.assertEqual(self.provider.opened, 0)
        self.assertNotIn(ORDER_SESSION_KEY, self.client.session)

    def test_an_order_with_nothing_to_pay_posts_without_a_token(self) -> None:
        Product.objects.update(has_free_shipping=True)
        Voucher.objects.create(code="GIFT", kind=Voucher.Kind.PERCENT, value=100)
        Cart.objects.update(discount_code="GIFT")
        page = self.client.get(CHECKOUT)
        self.assertContains(page, "Place order")
        response = self.pay(confirmation_token="", payment_amount=0)
        order = Order.objects.get()
        self.assertEqual(
            response["HX-Redirect"], reverse("checkout:thank-you", args=[order.token])
        )
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(self.provider.opened, 0)

    def test_a_discount_that_no_longer_holds_disables_the_pay_button(self) -> None:
        Voucher.objects.create(
            code="GONE", kind=Voucher.Kind.PERCENT, value=10, is_active=False
        )
        Cart.objects.update(discount_code="GONE")
        page = self.client.get(CHECKOUT)
        self.assertRegex(
            page.content.decode(), r"<button data-checkout-submit\s+disabled"
        )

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

    def test_a_reload_after_a_paid_order_goes_to_the_thank_you_page(self) -> None:
        self.pay()
        order = Order.objects.get()
        url = reverse("checkout:thank-you", args=[order.token])
        self.assertRedirects(
            self.client.get(CHECKOUT), url, fetch_redirect_response=False
        )
        self.assertEqual(self.pay()["HX-Redirect"], url)
        self.assertEqual(self.client.session[ORDER_SESSION_KEY], str(order.token))
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertNotIn(ORDER_SESSION_KEY, self.client.session)

    def test_the_session_keeps_the_order_when_paying_raises(self) -> None:
        self.client.raise_request_exception = False
        with patch("checkout.views.pay_order", side_effect=RuntimeError("boom")):
            response = self.pay()
        order = Order.objects.get()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.client.session[ORDER_SESSION_KEY], str(order.token))
        self.assertContains(self.client.get(CHECKOUT), "Payment wasn't completed.")
        self.assertEqual(CartLine.objects.count(), 1)

    def test_a_refused_payment_signs_nobody_up_for_news(self) -> None:
        self.provider.confirmed = PaymentRefusedError(
            reason="card_declined", customer_message="Your card was declined."
        )
        with patch("checkout.views.subscribe") as subscribe:
            self.pay(wants_news="on")
            self.client.get(CHECKOUT)
        subscribe.assert_not_called()

    def test_a_paid_order_signs_its_email_up_for_news_once(self) -> None:
        with patch("checkout.views.subscribe") as subscribe:
            self.pay(wants_news="on")
            order = Order.objects.get()
            self.client.get(reverse("checkout:thank-you", args=[order.token]))
        subscribe.assert_called_once_with(email="anna@example.com")

    def test_news_waits_for_the_bank_approval(self) -> None:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        with patch("checkout.views.subscribe") as subscribe:
            self.pay(wants_news="on")
            url = reverse("checkout:thank-you", args=[Order.objects.get().token])
            subscribe.assert_not_called()
            self.provider.closed = paid_state()
            self.client.get(url)
            self.client.get(url)
        subscribe.assert_called_once_with(email="anna@example.com")

    def test_a_second_order_waits_for_the_first_to_be_settled(self) -> None:
        self.provider.confirmed = PaymentProviderError("timeout")
        self.provider.closed = PaymentProviderError("down")
        self.pay()
        self.fill_cart()
        self.provider.confirmed = CheckoutSession(
            reference="pi_2", url="", expires_at=None, state=paid_state()
        )
        self.assertEqual(self.pay()["HX-Redirect"], CHECKOUT)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertContains(self.client.get(CHECKOUT), "check your payment just now")
        self.assertEqual(self.pay()["HX-Redirect"], CHECKOUT)
        self.assertEqual(Order.objects.count(), 1)

    def test_a_cart_ordered_by_another_post_goes_back_to_checkout(self) -> None:
        with patch("checkout.views.place_order", side_effect=CartGoneError()):
            response = self.pay()
        self.assertEqual(response["HX-Redirect"], CHECKOUT)
        self.assertFalse(Payment.objects.exists())

    def test_a_post_without_a_cart_goes_back_to_checkout(self) -> None:
        Cart.objects.all().delete()
        self.assertEqual(self.pay()["HX-Redirect"], CHECKOUT)

    def approval(self) -> Order:
        self.provider.confirmed = CheckoutSession(
            reference="pi_1", url="", expires_at=None, client_secret="pi_1_secret_x"
        )
        self.pay()
        return Order.objects.get()

    def test_a_reload_during_the_bank_approval_cancels_nothing(self) -> None:
        order = self.approval()
        self.provider.resumed = self.provider.confirmed
        page = self.client.get(CHECKOUT)
        self.assertTemplateUsed(page, "checkout/pages/approve.html")
        self.assertContains(page, "Finish approving your payment")
        self.assertContains(page, "<div data-payment-resume\n")
        self.assertContains(page, 'data-payment-script="https://js.example/pay.js"')
        self.assertContains(page, 'data-payment-key="pk_x"')
        self.assertContains(page, 'data-payment-secret="pi_1_secret_x"')
        self.assertContains(
            page,
            f'data-payment-done="{reverse("checkout:thank-you", args=[order.token])}"',
        )
        self.assertContains(page, f'data-payment-failed="{FAILED}"')
        self.assertContains(page, "data-payment-resume-start")
        self.assertContains(page, "data-payment-resume-error")
        self.assertContains(page, f'action="{CANCEL}"')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.UNCONFIRMED)
        self.assertEqual(Payment.objects.get().status, Payment.Status.PENDING)
        self.assertEqual(self.client.session[ORDER_SESSION_KEY], str(order.token))
        self.assertFalse(Cart.objects.exists())

    def test_giving_up_the_bank_approval_gives_the_cart_back(self) -> None:
        self.approval()
        with patch(
            "checkout.views.pending_approval", return_value="pi_1_secret_x"
        ) as pending:
            canceled = self.client.post(CANCEL)
            self.assertRedirects(canceled, FAILED, fetch_redirect_response=False)
            page = self.client.get(FAILED)
        pending.assert_not_called()
        self.assertContains(page, "Payment wasn't completed.")
        self.assertContains(page, 'value="Herengracht 1"')
        self.assertEqual(Payment.objects.get().status, Payment.Status.CANCELED)
        self.assertEqual(Order.objects.get().status, Order.Status.CANCELED)
        self.assertEqual(CartLine.objects.count(), 1)
        self.assertNotIn(ORDER_SESSION_KEY, self.client.session)

    def test_an_unreachable_provider_never_closes_a_waiting_approval(self) -> None:
        order = self.approval()
        with patch(
            "checkout.views.pending_approval", side_effect=PaymentUnavailableError()
        ):
            page = self.client.get(CHECKOUT)
        self.assertContains(page, "check your payment just now")
        self.assertEqual(Payment.objects.get().status, Payment.Status.PENDING)
        self.assertEqual(self.client.session[ORDER_SESSION_KEY], str(order.token))

    def test_the_account_panel_waits_for_a_confirmed_order(self) -> None:
        order = self.approval()
        url = reverse("checkout:thank-you", args=[order.token])
        self.provider.closed = CheckoutState(status=Payment.Status.PENDING)
        page = self.client.get(url)
        self.assertContains(page, "Confirming your payment")
        self.assertNotContains(page, "order-account")
        posted = self.client.post(url, {"password": "a-long-password"})
        self.assertRedirects(posted, url, fetch_redirect_response=False)
        self.assertFalse(User.objects.exists())
        self.provider.closed = paid_state()
        page = self.client.get(url)
        self.assertContains(page, "order-account")
        self.assertContains(page, '<span class="ph-no-capture">anna@example.com</span>')
        self.assertContains(
            page, '<em class="ph-no-capture text-inverse-accent">Anna.</em>'
        )
        self.client.post(url, {"password": "a-long-password"}, headers=FRAGMENT)
        self.assertTrue(User.objects.filter(email="anna@example.com").exists())

    def test_the_thank_you_poll_asks_the_provider_when_due(self) -> None:
        order = self.approval()
        url = reverse("checkout:thank-you", args=[order.token])
        self.provider.closed = CheckoutState(status=Payment.Status.PROCESSING)
        self.client.get(url)
        self.provider.closed = paid_state()
        self.assertEqual(self.client.get(url, headers=FRAGMENT).status_code, 204)
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        session = self.client.session
        session[SYNC_SESSION_KEY] -= 31
        session.save()
        self.assertEqual(self.client.get(url, headers=FRAGMENT)["HX-Refresh"], "true")
        order.refresh_from_db()
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)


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

    def test_the_hosted_page_shows_each_piece_and_the_delivery_window(self) -> None:
        ProductVariant.objects.filter(pk=self.variant.pk).update(name="Bronze")
        first = ProductImage.objects.create(product=self.product, image=photo())
        ProductImage.objects.create(product=self.product, image=photo())
        self.post()
        contents = self.provider.contents
        line = contents.items[0]
        self.assertEqual(
            (line.name, line.description, line.sku), ("Heron", "Bronze", "HERON")
        )
        self.assertEqual(
            line.image_url, f"https://shop.example{getattr(first, LINE_PHOTO).url}"
        )
        self.assertTrue(line.image_url.endswith(".jpg"))
        self.assertEqual(contents.delivery.unit_amount, Decimal(5))
        self.assertEqual(
            (contents.min_delivery_days, contents.max_delivery_days), (3, 6)
        )

    def test_free_delivery_still_shows_its_window(self) -> None:
        Product.objects.filter(pk=self.product.pk).update(has_free_shipping=True)
        self.post()
        contents = self.provider.contents
        self.assertEqual(contents.items[0].image_url, "")
        self.assertEqual(contents.delivery.unit_amount, Decimal(0))
        self.assertEqual(
            (contents.min_delivery_days, contents.max_delivery_days), (3, 6)
        )
