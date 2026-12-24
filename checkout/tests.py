import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from cart.exceptions import CartGoneError
from cart.models import Cart, CartLine
from cart.session import SESSION_KEY
from catalog.models import Product, ProductImage, ProductVariant
from catalog.testing import make_product
from checkout.forms import initial_details
from checkout.views import ORDER_SESSION_KEY, SYNC_SESSION_KEY
from common.testing import FRAGMENT, page_settings, png
from discounts.models import Voucher
from orders.models import Fulfillment, Order
from orders.services import reopen_checkout, ship_fulfillment
from payments.exceptions import PaymentUnavailableError
from payments.models import Customer, Payment
from payments.providers.base import (
    CheckoutContents,
    CheckoutSession,
    CheckoutState,
    PaymentProviderError,
    PaymentRefusedError,
)
from payments.services import LINE_PHOTO
from payments.testing import FakeOnPageProvider, paid_state
from quotes.models import Quote
from quotes.services import send_price
from shipping.models import ShippingMethod, ShippingRate
from suppliers.models import Supplier, SupplierStock

CHECKOUT = reverse("checkout:checkout")
CANCEL = reverse("checkout:cancel")
FAILED = f"{CHECKOUT}?approval=failed"
TOTAL = 12500
PAID = paid_state(amount=Decimal("125.00"))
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
        self.product = make_product("Heron")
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
        self.provider = FakeOnPageProvider()
        self.provider.resumed = CheckoutSession(
            reference="pi_1", url="", expires_at=None
        )
        self.provider.confirmed = replace(self.provider.resumed, state=PAID)
        super().setUp()

    def pay(self, **fields: object) -> Any:
        return self.post(
            **{"confirmation_token": "ctoken_1", "payment_amount": TOTAL, **fields}
        )

    def track_stock(self, is_tracked: bool) -> None:
        ProductVariant.objects.update(track_inventory=is_tracked)

    def stock(self) -> tuple[int, int]:
        row = SupplierStock.objects.get()
        return row.quantity, row.quantity_allocated

    def test_the_page_shows_the_payment_form_and_what_is_charged(self) -> None:
        page = self.client.get(CHECKOUT)
        self.assertContains(page, 'data-payment-key="pk"')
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
            reference="pi_2", url="", expires_at=None, state=PAID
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
        self.assertEqual(self.provider.intents, 0)
        self.assertEqual(CartLine.objects.count(), 1)

    def test_a_zero_amount_for_a_cart_that_costs_places_nothing(self) -> None:
        response = self.pay(confirmation_token="", payment_amount=0)
        self.assertContains(response, "Your total changed")
        self.assertFalse(Order.objects.exists())
        self.assertEqual(self.provider.intents, 0)

    def test_stock_gone_since_the_page_opened_creates_no_payment(self) -> None:
        SupplierStock.objects.update(quantity=0)
        response = self.pay()
        self.assertContains(response, "no longer available in that number")
        self.assertFalse(Payment.objects.exists())
        self.assertEqual(self.provider.intents, 0)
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
        self.assertEqual(self.provider.intents, 0)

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
        self.provider.closed = PAID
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
        self.provider.closed = PAID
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
            self.provider.closed = PAID
            self.client.get(url)
            self.client.get(url)
        subscribe.assert_called_once_with(email="anna@example.com")

    def test_a_second_order_waits_for_the_first_to_be_settled(self) -> None:
        self.provider.confirmed = PaymentProviderError("timeout")
        self.provider.closed = PaymentProviderError("down")
        self.pay()
        self.fill_cart()
        self.provider.confirmed = CheckoutSession(
            reference="pi_2", url="", expires_at=None, state=PAID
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
        return Order.objects.latest("pk")

    def test_a_reload_during_the_bank_approval_cancels_nothing(self) -> None:
        order = self.approval()
        self.provider.resumed = self.provider.confirmed
        page = self.client.get(CHECKOUT)
        self.assertTemplateUsed(page, "checkout/pages/approve.html")
        self.assertContains(page, "Finish approving your payment")
        self.assertContains(page, "<div data-payment-resume\n")
        self.assertContains(page, 'data-payment-script="https://js.example/pay.js"')
        self.assertContains(page, 'data-payment-key="pk"')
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

    def test_a_reservation_is_undone_after_stock_tracking_changed(self) -> None:
        for is_tracked, reserved in ((True, 1), (False, 0)):
            with self.subTest(is_tracked=is_tracked):
                self.track_stock(is_tracked)
                self.approval()
                self.assertEqual(self.stock(), (3, reserved))
                self.track_stock(not is_tracked)
                self.client.post(CANCEL)
                page = self.client.get(FAILED)
                self.assertContains(page, "Payment wasn't completed.")
                self.assertEqual(self.stock(), (3, 0))
                self.assertEqual(CartLine.objects.count(), 1)

    def test_a_shipment_takes_only_what_its_order_reserved(self) -> None:
        for is_tracked, taken in ((True, 1), (False, 0)):
            with self.subTest(is_tracked=is_tracked):
                self.track_stock(is_tracked)
                self.fill_cart()
                quantity, _ = self.stock()
                self.pay()
                self.track_stock(not is_tracked)
                ship_fulfillment(fulfillment=Fulfillment.objects.latest("pk"))
                self.assertEqual(self.stock(), (quantity - taken, 0))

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
        self.provider.closed = PAID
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
        self.provider.closed = PAID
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
        first, _ = (
            ProductImage.objects.create(
                product=self.product, image=ContentFile(png(), name="heron.png")
            )
            for _ in range(2)
        )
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


class CompanyOrderTests(CheckoutTestCase):
    def setUp(self) -> None:
        self.provider = HostedProvider()
        super().setUp()

    def test_the_company_is_billed_and_shown_on_the_order(self) -> None:
        self.post(for_company="on", company="Visser BV", vat_number="nl 1234.56789 b01")
        address = Order.objects.get().billing_address
        assert address is not None
        self.assertEqual(
            (address.company, address.vat_number), ("Visser BV", "NL123456789B01")
        )

    def test_a_company_with_its_own_address_leaves_the_delivery_address_alone(
        self,
    ) -> None:
        billing = {
            f"billing_{name}": DETAILS[f"shipping_{name}"]
            for name in (
                "country",
                "first_name",
                "last_name",
                "address",
                "postcode",
                "city",
            )
        }
        self.post(billing_same="", for_company="on", company="Visser BV", **billing)
        order = Order.objects.get()
        assert order.billing_address is not None and order.shipping_address is not None
        self.assertEqual(order.billing_address.company, "Visser BV")
        self.assertEqual(order.shipping_address.company, "")
        initial = initial_details(cart=reopen_checkout(order=order), user=None)
        self.assertEqual(
            (initial["for_company"], initial["company"]), (True, "Visser BV")
        )

    def test_a_company_needs_a_name_and_a_number_of_the_right_shape(self) -> None:
        for fields, error in (
            ({"company": ""}, "Enter the company&#x27;s name"),
            ({"company": "Visser BV", "vat_number": "12"}, "Start with the country"),
        ):
            with self.subTest(fields=fields):
                page = self.post(for_company="on", **fields)
                self.assertContains(page, error)
                self.assertFalse(Order.objects.exists())

    def test_an_unticked_box_drops_what_was_typed(self) -> None:
        self.post(company="Visser BV", vat_number="12")
        address = Order.objects.get().billing_address
        assert address is not None
        self.assertEqual((address.company, address.vat_number), ("", ""))


REQUEST = reverse("checkout:quote-request")
ASKED = {"country": "NL", "postal_code": "1015 BA", "email": "anna@example.com"}


class QuotePageTests(CheckoutTestCase):
    """A cart with a parcel piece and a 60 kg statue."""

    def setUp(self) -> None:
        self.provider = HostedProvider()
        super().setUp()
        self.statue = ProductVariant.objects.create(
            product=make_product("Titan"),
            sku="TITAN",
            is_default=True,
            price=Decimal("900.00"),
            weight_grams=60_000,
            is_freight_only=True,
        )
        SupplierStock.objects.create(
            supplier=Supplier.objects.get(), variant=self.statue, quantity=1
        )

    def add_statue(self) -> None:
        self.client.post(reverse("checkout:quote-add"), {"variant": self.statue.pk})

    def ask(self, **fields: object) -> Quote:
        self.add_statue()
        page = self.client.post(REQUEST, {**ASKED, **fields}, headers=FRAGMENT)
        quote = Quote.objects.get()
        self.assertIn(str(quote.token), page["HX-Redirect"])
        return quote

    def priced(self) -> Quote:
        return send_price(
            quote=self.ask(note="Third floor", company="Visser BV", for_company="on"),
            delivery_price=Decimal(180),
            delivery_cost=Decimal(150),
            min_days=5,
            max_days=8,
            return_cost=Decimal(200),
        )

    def url(self, quote: Quote, name: str = "quote") -> str:
        return reverse(f"checkout:{name}", args=[quote.token])

    def test_the_product_page_asks_instead_of_selling(self) -> None:
        url = reverse("shop:product", args=[self.statue.product.slug])
        self.assertContains(self.client.get(url), "Ask for a delivery price")
        self.assertNotContains(self.client.get(url), "Add to cart")
        self.ask()
        self.assertContains(self.client.get(url), "You asked for a delivery price")

    def test_adding_twice_keeps_one_and_opens_the_request(self) -> None:
        self.add_statue()
        self.add_statue()
        self.assertEqual(self.cart.lines.get(variant=self.statue).quantity, 1)
        page = self.client.get(REQUEST)
        self.assertContains(page, "Titan")
        self.assertContains(page, "1 other piece in your cart")

    def test_the_checkout_leaves_the_heavy_piece_out_and_says_so(self) -> None:
        self.add_statue()
        page = self.client.get(CHECKOUT)
        self.assertContains(page, "Not in this order: Titan")
        self.assertContains(page, "125.00")
        self.cart.lines.filter(variant=self.variant).delete()
        self.assertRedirects(self.client.get(CHECKOUT), REQUEST)

    def test_the_drawer_offers_both_ways(self) -> None:
        self.add_statue()
        page = self.client.get(reverse("shop:home"))
        self.assertContains(page, "Go to checkout\n")
        self.assertContains(page, "with 1 piece")
        self.assertContains(page, "Ask for its delivery price")
        self.assertContains(page, f"{REQUEST}?pieces=all")

    def test_a_request_outside_the_eu_is_refused(self) -> None:
        self.add_statue()
        page = self.client.post(REQUEST, {**ASKED, "country": "CH"}, headers=FRAGMENT)
        self.assertContains(page, "within the European Union only")
        self.assertFalse(Quote.objects.exists())

    def test_pieces_that_ship_online_lead_to_the_checkout(self) -> None:
        page = self.client.get(REQUEST, {"pieces": "all", "country": "NL"})
        self.assertContains(page, "You can order these online")
        self.assertNotContains(page, "Send the request")

    def test_a_refresh_brings_the_pieces_and_the_button(self) -> None:
        self.add_statue()
        page = self.client.get(REQUEST, {"country": "NL"}, headers=FRAGMENT)
        self.assertContains(page, "Titan")
        self.assertContains(page, 'hx-target="#quote-submit"')
        self.assertNotContains(page, "<html")

    def test_a_link_holder_sees_no_email_and_no_note(self) -> None:
        quote = self.priced()
        own = self.client.get(self.url(quote))
        self.assertContains(own, "Third floor")
        other = self.client_class().get(self.url(quote))
        self.assertContains(other, "1,080.00")
        for text in ("Third floor", "anna@example.com"):
            self.assertNotContains(other, text)

    def test_only_the_asker_corrects_the_address(self) -> None:
        quote = self.ask()
        fields = {"email": "bea@example.com"}
        url = self.url(quote, "quote-email")
        self.client_class().post(url, fields)
        quote.refresh_from_db()
        self.assertEqual(quote.email, "anna@example.com")
        page = self.client.post(url, {"email": "bea"}, headers=FRAGMENT)
        self.assertContains(page, "Send it there")
        self.assertNotContains(page, "<html")
        self.client.post(url, fields)
        quote.refresh_from_db()
        self.assertEqual(quote.email, "bea@example.com")

    def test_a_quote_is_ordered_at_its_prices_and_leaves_the_cart(self) -> None:
        quote = self.priced()
        checkout = self.url(quote, "quote-checkout")
        self.assertContains(self.client.get(checkout), "1,080.00")
        page = self.client.post(
            checkout,
            {**DETAILS, "shipping_country": "DE", "shipping_postcode": "10115"},
            headers=FRAGMENT,
        )
        self.assertEqual(page["HX-Redirect"], "https://pay.example/cs_1")
        order = Order.objects.get()
        assert order.shipping_address is not None
        self.assertEqual((order.quote, order.total), (quote, Decimal("1080.00")))
        self.assertEqual(
            (order.shipping_address.country, order.shipping_address.postal_code),
            ("NL", "1015 BA"),
        )
        self.assertEqual(self.cart.lines.get().variant, self.variant)
        self.assertContains(self.client.get(self.url(quote)), "Start the payment again")
        self.assertRedirects(self.client.get(checkout), self.url(quote))

    def test_a_closed_quote_is_not_ordered(self) -> None:
        quote = self.priced()
        self.client.post(self.url(quote), {"action": "close"})
        checkout = self.url(quote, "quote-checkout")
        self.assertRedirects(self.client.post(checkout, DETAILS), self.url(quote))
        self.assertFalse(Order.objects.exists())

    def test_the_pieces_go_back_to_the_cart_of_whoever_asks(self) -> None:
        quote = self.ask()
        page = self.client.post(self.url(quote), {"action": "change"})
        self.assertRedirects(page, f"{REQUEST}?pieces=all")
        self.assertEqual(self.cart.lines.count(), 2)

    def test_a_closed_quote_opens_again(self) -> None:
        quote = self.priced()
        self.client.post(self.url(quote), {"action": "close"})
        self.assertContains(self.client.get(self.url(quote)), "Open it again")
        self.client.post(self.url(quote, "quote-repeat"))
        self.assertContains(self.client.get(self.url(quote)), "Accept and order")

    def test_leaving_the_payment_opens_the_quote_again(self) -> None:
        quote = self.priced()
        checkout = self.url(quote, "quote-checkout")
        self.client.post(checkout, DETAILS)
        with patch("checkout.views.close_order_payment", return_value=None):
            page = self.client.get(CHECKOUT, follow=True)
        self.assertContains(page, "Nothing has been charged. The quote is still open.")
        self.assertEqual(Order.objects.get().status, Order.Status.CANCELED)
        self.assertContains(self.client.get(checkout), "Herengracht 1")
        self.assertNotContains(self.client_class().get(checkout), "Herengracht 1")

    def test_an_unfinished_payment_can_be_started_again(self) -> None:
        quote = self.priced()
        self.client.post(self.url(quote, "quote-checkout"), DETAILS)
        with patch("checkout.quote_views.close_order_payment", return_value=None):
            page = self.client.post(self.url(quote), {"action": "release"}, follow=True)
        self.assertContains(page, "Accept and order")

    def test_the_thank_you_page_gives_the_agreed_days(self) -> None:
        quote = self.priced()
        self.client.post(self.url(quote, "quote-checkout"), DETAILS)
        order = Order.objects.get()
        Order.objects.filter(pk=order.pk).update(
            payment_status=Order.PaymentStatus.PAID
        )
        page = self.client.get(reverse("checkout:thank-you", args=[order.token]))
        self.assertContains(page, "Within 5 to 8 working days")
        self.assertNotContains(page, "Leaves the workshop")
