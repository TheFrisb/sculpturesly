from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Address, User
from cart.exceptions import QuantityUnavailableError
from cart.models import Cart, CartLine
from cart.selectors import get_cart_summary, get_cart_totals
from catalog.models import ProductVariant
from catalog.testing import make_product
from common.testing import page_settings
from orders.exceptions import OrderPaidError
from orders.models import Order
from orders.selectors import get_order_detail
from orders.services import mark_order_paid, place_order
from quotes.exceptions import (
    DaysTooFewError,
    NoPieceLeftError,
    NothingToQuoteError,
    PriceIncompleteError,
    QuoteBeingPaidError,
    QuoteClosedError,
    QuoteExpiredError,
    ReturnCostRequiredError,
)
from quotes.models import Quote
from quotes.selectors import QuoteState, get_cart_offer, get_quote_detail
from quotes.services import (
    close_quote,
    correct_quote_email,
    delete_ended_quotes,
    follow_up_requests,
    open_quote_cart,
    order_quote,
    refuse_quote,
    release_quote_order,
    remind_buyers,
    repeat_quote,
    request_quote,
    send_price,
    take_pieces_back,
    tell_quote_paid,
)
from shipping.models import ShippingMethod, ShippingRate
from shop.templatetags.shop import parcel_note
from suppliers.models import Supplier, SupplierStock
from suppliers.services import set_variant_weight

TERMS: dict[str, Any] = {
    "delivery_price": Decimal("180.00"),
    "delivery_cost": Decimal("150.00"),
    "min_days": 5,
    "max_days": 8,
    "return_cost": Decimal("200.00"),
}


@page_settings
@override_settings(
    SITE_URL="https://shop.example",
    STORE_CURRENCY="EUR",
    NEW_ORDER_EMAIL="store@shop.example",
)
class QuoteTestCase(TestCase):
    """A cart with a 60 kg statue and a parcel piece, shipped by one supplier."""

    def setUp(self) -> None:
        self.supplier = Supplier.objects.create(
            name="Foundry", slug="foundry", code="F", country="NL"
        )
        self.statue = self.make_variant(sku="STATUE", price=900, weight=60_000)
        self.heron = self.make_variant(sku="HERON", price=120, weight=2000)
        method = ShippingMethod.objects.create(supplier=self.supplier, name="Parcel")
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
        for variant in (self.statue, self.heron):
            CartLine.objects.create(cart=self.cart, variant=variant, quantity=1)

    def make_variant(
        self, *, sku: str, price: int, weight: int | None
    ) -> ProductVariant:
        variant = ProductVariant.objects.create(
            product=make_product(sku.title()),
            sku=sku,
            is_default=True,
            price=Decimal(price),
            weight_grams=weight,
            is_freight_only=weight is None or weight > 30_000,
        )
        SupplierStock.objects.create(
            supplier=self.supplier, variant=variant, quantity=3
        )
        return variant

    def ask(self, **fields: Any) -> Quote:
        with self.captureOnCommitCallbacks(execute=True):
            return request_quote(
                cart=fields.pop("cart", self.cart),
                email="Anna@Example.com",
                country="NL",
                postal_code="1015 BA",
                **fields,
            )

    def price(self, quote: Quote, **terms: Any) -> Quote:
        with self.captureOnCommitCallbacks(execute=True):
            return send_price(quote=quote, **{**TERMS, **terms})

    def order(self, quote: Quote, *, email: str = "anna@example.com") -> Order:
        address = Address(
            first_name="Anna",
            last_name="Visser",
            street_address_1="Herengracht 1",
            postal_code="1015 BA",
            city="Amsterdam",
            country="NL",
        )
        return order_quote(
            quote=quote,
            email=email,
            shipping_address=address,
            billing_address=None,
            customer_note="",
        )

    def state(self, quote: Quote) -> QuoteState:
        return get_quote_detail(quote=Quote.objects.get(pk=quote.pk)).state

    def subjects(self, *, to: str = "anna@example.com") -> list[str]:
        return [str(message.subject) for message in mail.outbox if message.to == [to]]


class CartOfferTests(QuoteTestCase):
    def test_a_mixed_cart_can_be_ordered_in_part_and_asked_for(self) -> None:
        offer = get_cart_offer(cart=self.cart, country="NL")
        self.assertTrue(offer.can_order and offer.can_ask)
        self.assertEqual(
            [line.line.variant for line in offer.summary.waiting], [self.statue]
        )
        assert offer.delivery is not None
        self.assertEqual(offer.delivery.price, Decimal(5))

    def test_a_country_without_a_rate_can_only_be_asked_for(self) -> None:
        self.cart.lines.filter(variant=self.statue).delete()
        offer = get_cart_offer(cart=self.cart, country="PT")
        self.assertEqual((offer.can_order, offer.can_ask), (False, True))

    def test_a_country_we_cannot_serve_counts_as_unknown(self) -> None:
        offer = get_cart_offer(cart=self.cart, country="CH")
        self.assertEqual((offer.country, offer.totals), ("", None))

    def test_the_total_holds_delivery_once_the_country_is_known(self) -> None:
        self.cart.lines.filter(variant=self.statue).delete()
        for country, total in (("NL", 125), ("", 120)):
            with self.subTest(country=country):
                offer = get_cart_offer(cart=self.cart, country=country)
                self.assertEqual(offer.total, Decimal(total))

    def test_a_sold_out_piece_leaves_the_offer_but_not_the_order(self) -> None:
        SupplierStock.objects.filter(variant=self.heron).update(quantity=0)
        offer = get_cart_offer(cart=self.cart, country="NL", leaves_sold_out=True)
        self.assertEqual(
            [priced.line.variant for priced in offer.summary.sold_out], [self.heron]
        )
        self.assertEqual(offer.subtotal, Decimal(900))
        self.assertEqual(get_cart_summary(cart=self.cart).sold_out, [])

    def test_the_parcels_tell_the_room_that_is_left(self) -> None:
        self.cart.lines.filter(variant=self.statue).delete()
        ShippingMethod.objects.update(max_items_per_package=3, max_packages=2)
        SupplierStock.objects.update(quantity=9)
        for quantity, note in (
            (1, "Two more, up to 28 kg in all, travel for this price."),
            (2, "One more, up to 26 kg, travels for this price."),
            (3, "One more starts a second parcel, from 5.00 extra."),
            (4, "Includes 5.00 for a second parcel."),
            (6, "Two full parcels, the most one online order holds."),
        ):
            with self.subTest(quantity=quantity):
                self.cart.lines.update(quantity=quantity)
                offer = get_cart_offer(cart=self.cart, country="NL")
                assert offer.totals is not None
                self.assertEqual(parcel_note(offer.totals.shipping.parcels), note)

    def test_the_checkout_leaves_the_waiting_piece_in_the_cart(self) -> None:
        self.cart.email = "anna@example.com"
        self.cart.shipping_address = Address.objects.create(
            first_name="Anna",
            last_name="Visser",
            street_address_1="Herengracht 1",
            postal_code="1015 BA",
            city="Amsterdam",
            country="NL",
        )
        self.cart.save()
        order = place_order(cart=self.cart)
        self.assertEqual([line.sku for line in order.lines.all()], ["HERON"])
        self.assertEqual(
            [line.variant for line in Cart.objects.get(pk=self.cart.pk).lines.all()],
            [self.statue],
        )


class RequestTests(QuoteTestCase):
    def test_only_the_waiting_piece_leaves_the_cart(self) -> None:
        quote = self.ask()
        self.assertEqual([line.variant for line in quote.lines.all()], [self.statue])
        self.assertEqual([line.variant for line in self.cart.lines.all()], [self.heron])
        self.assertEqual(quote.email, "anna@example.com")
        self.assertEqual(len(self.subjects()), 1)
        self.assertEqual(len(mail.outbox), 2)

    def test_the_whole_cart_can_be_asked_for(self) -> None:
        quote = self.ask(is_whole_cart=True)
        self.assertEqual(quote.lines.count(), 2)
        self.assertFalse(self.cart.lines.exists())

    def test_nothing_to_ask_and_too_little_stock_are_refused(self) -> None:
        SupplierStock.objects.filter(variant=self.statue).update(quantity=0)
        with self.assertRaises(QuantityUnavailableError):
            self.ask()
        self.cart.lines.filter(variant=self.statue).delete()
        with self.assertRaises(NothingToQuoteError):
            self.ask()
        self.assertFalse(Quote.objects.exists())

    def test_the_email_can_be_corrected_while_the_quote_is_open(self) -> None:
        quote = self.ask()
        with self.captureOnCommitCallbacks(execute=True):
            correct_quote_email(quote=quote, email="bea@example.com")
        self.assertEqual(len(self.subjects(to="bea@example.com")), 1)
        close_quote(quote=quote)
        with self.assertRaises(QuoteClosedError):
            correct_quote_email(quote=quote, email="carl@example.com")


class PriceTests(QuoteTestCase):
    def test_the_prices_hold_when_the_piece_gets_dearer(self) -> None:
        quote = self.price(self.ask())
        ProductVariant.objects.filter(pk=self.statue.pk).update(price=1500)
        detail = get_quote_detail(quote=quote)
        self.assertEqual(detail.state, QuoteState.PRICED)
        self.assertEqual(detail.total, Decimal("1080.00"))
        cart = open_quote_cart(quote=quote)
        totals = get_cart_totals(
            summary=get_cart_summary(cart=cart, is_orderable=True), country="NL"
        )
        self.assertEqual(totals.total, Decimal("1080.00"))
        self.assertIn("1,080", self.subjects()[-1])

    def test_an_incomplete_answer_is_not_sent(self) -> None:
        quote = self.ask()
        for terms, error in (
            ({"delivery_cost": None}, PriceIncompleteError),
            (dict.fromkeys(TERMS), PriceIncompleteError),
            ({"min_days": 9}, DaysTooFewError),
            ({"min_days": 1, "max_days": 1}, DaysTooFewError),
            ({"return_cost": None}, ReturnCostRequiredError),
        ):
            with self.subTest(terms=terms), self.assertRaises(error):
                self.price(quote, **terms)
        quote.lines.update(is_left_out=True)
        with self.assertRaises(NoPieceLeftError):
            self.price(quote)
        self.assertEqual(self.state(quote), QuoteState.REQUESTED)
        self.assertEqual(len(self.subjects()), 1)

    def test_a_weight_on_file_gives_the_parcel_price(self) -> None:
        ProductVariant.objects.filter(pk=self.statue.pk).update(weight_grams=None)
        quote = self.ask()
        set_variant_weight(variant=self.statue, weight_grams=8000)
        quote = self.price(quote, **dict.fromkeys(TERMS))
        self.assertEqual(
            (quote.delivery_price, quote.min_days, quote.max_days), (Decimal(5), 3, 6)
        )

    def test_a_piece_left_out_is_not_charged(self) -> None:
        quote = self.ask(is_whole_cart=True)
        quote.lines.filter(variant=self.statue).update(is_left_out=True)
        quote = self.price(quote, return_cost=None)
        detail = get_quote_detail(quote=quote)
        self.assertEqual(detail.total, Decimal("300.00"))
        order = self.order(quote)
        self.assertEqual([line.sku for line in order.lines.all()], ["HERON"])

    def test_a_refusal_is_emailed_once(self) -> None:
        quote = self.ask()
        with self.captureOnCommitCallbacks(execute=True):
            refuse_quote(quote=quote, message="No carrier takes it.")
        self.assertIn("No carrier takes it.", str(mail.outbox[-1].body))
        with self.assertRaises(QuoteClosedError):
            refuse_quote(quote=quote)


class OrderTests(QuoteTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.quote = self.price(self.ask())

    def test_the_order_takes_the_agreed_figures(self) -> None:
        order = self.order(self.quote)
        self.assertEqual(
            (order.shipping_price, order.total), (Decimal(180), Decimal(1080))
        )
        self.assertEqual(order.quote, self.quote)
        detail = get_order_detail(order=order)
        self.assertTrue(detail.is_agreed)
        self.assertEqual((detail.min_delivery_days, detail.max_delivery_days), (4, 6))
        self.assertEqual(self.state(self.quote), QuoteState.PAYING)
        self.assertEqual(self.cart.lines.count(), 1)

    def test_an_order_is_made_once(self) -> None:
        self.order(self.quote)
        for step in (open_quote_cart, close_quote, repeat_quote):
            with (
                self.subTest(step=step.__name__),
                self.assertRaises((QuoteBeingPaidError, QuoteClosedError)),
            ):
                step(quote=self.quote)
        with self.assertRaises(QuoteBeingPaidError):
            take_pieces_back(quote=self.quote, cart=self.cart)

    def test_an_unpaid_order_gives_the_quote_and_the_stock_back(self) -> None:
        order = self.order(self.quote)
        release_quote_order(order=order)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELED)
        self.assertEqual(self.state(self.quote), QuoteState.PRICED)
        again = self.order(self.quote)
        self.assertEqual(again.total, order.total)

    def test_a_paid_order_stays_and_the_asker_hears_of_it(self) -> None:
        order = self.order(self.quote, email="partner@example.com")
        with self.captureOnCommitCallbacks(execute=True):
            tell_quote_paid(order=mark_order_paid(order=order))
        self.assertEqual(self.subjects()[-1], "Your quote was paid")
        self.assertEqual(self.state(self.quote), QuoteState.ORDERED)
        with self.assertRaises(OrderPaidError):
            release_quote_order(order=order)

    def test_a_sold_piece_stops_the_order(self) -> None:
        SupplierStock.objects.filter(variant=self.statue).update(quantity=0)
        detail = get_quote_detail(quote=self.quote)
        self.assertEqual(len(detail.short_lines), 1)
        with self.assertRaises(QuantityUnavailableError):
            self.order(self.quote)
        self.assertFalse(Order.objects.exists())

    def test_an_expired_price_is_not_accepted_and_can_be_asked_again(self) -> None:
        yesterday = timezone.localdate() - timedelta(days=1)
        Quote.objects.filter(pk=self.quote.pk).update(expires_on=yesterday)
        self.quote.refresh_from_db()
        self.assertEqual(self.state(self.quote), QuoteState.EXPIRED)
        with self.assertRaises(QuoteExpiredError):
            open_quote_cart(quote=self.quote)
        quote = repeat_quote(quote=self.quote)
        self.assertEqual(self.state(quote), QuoteState.REQUESTED)
        self.assertIsNone(quote.delivery_price)

    def test_a_closed_price_that_holds_opens_again(self) -> None:
        close_quote(quote=self.quote)
        self.assertEqual(self.state(self.quote), QuoteState.CLOSED)
        repeat_quote(quote=self.quote)
        self.assertEqual(self.state(self.quote), QuoteState.PRICED)

    def test_the_pieces_can_go_back_to_the_cart(self) -> None:
        take_pieces_back(quote=self.quote, cart=self.cart)
        self.assertEqual(self.cart.lines.count(), 2)
        self.assertEqual(self.state(self.quote), QuoteState.CLOSED)


class SweepTests(QuoteTestCase):
    def test_a_late_request_gets_a_new_day_twice_and_then_an_error(self) -> None:
        quote = self.ask()
        past = timezone.localdate() - timedelta(days=1)
        for _ in range(settings.QUOTE_MAX_DELAYS):
            Quote.objects.filter(pk=quote.pk).update(due_on=past)
            with self.captureOnCommitCallbacks(execute=True):
                follow_up_requests()
        self.assertEqual(len(self.subjects()), 3)
        quote.refresh_from_db()
        self.assertGreater(quote.due_on, timezone.localdate())
        Quote.objects.filter(pk=quote.pk).update(due_on=past)
        with self.assertLogs("quotes.services", "ERROR"):
            follow_up_requests()

    def test_a_buyer_is_reminded_once(self) -> None:
        quote = self.price(self.ask())
        self.assertEqual(remind_buyers(), 0)
        Quote.objects.filter(pk=quote.pk).update(
            expires_on=timezone.localdate() + timedelta(days=2)
        )
        self.assertEqual((remind_buyers(), remind_buyers()), (1, 0))

    def test_ended_quotes_are_deleted_and_their_orders_kept(self) -> None:
        closed, expired, ordered = (
            self.ask(cart=self.refill(), is_whole_cart=True) for _ in range(3)
        )
        for quote in (expired, ordered):
            self.price(quote)
        order = self.order(ordered)
        mark_order_paid(order=order)
        close_quote(quote=closed)
        self.assertEqual(delete_ended_quotes(), 0)
        long_ago = timezone.now() - timedelta(days=settings.QUOTE_RETENTION_DAYS + 1)
        Quote.objects.filter(pk=closed.pk).update(ended_at=long_ago)
        Quote.objects.exclude(pk=closed.pk).update(expires_on=long_ago.date())
        self.assertEqual(delete_ended_quotes(), 3)
        order.refresh_from_db()
        self.assertIsNone(order.quote)

    def refill(self) -> Cart:
        cart = Cart.objects.create()
        CartLine.objects.create(cart=cart, variant=self.statue, quantity=1)
        return cart


class AdminTests(QuoteTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(
            User.objects.create_superuser("owner", "owner@example.com", "x")
        )
        ProductVariant.objects.filter(pk=self.statue.pk).update(weight_grams=None)
        self.quote = self.ask()
        self.url = reverse("admin:quotes_quote_change", args=[self.quote.pk])

    def post(self, **fields: Any) -> str:
        line = self.quote.lines.get()
        with self.captureOnCommitCallbacks(execute=True):
            page = self.client.post(
                self.url,
                {
                    "lines-TOTAL_FORMS": 1,
                    "lines-INITIAL_FORMS": 1,
                    "lines-0-id": line.pk,
                    "lines-0-quote": self.quote.pk,
                    **fields,
                },
                follow=True,
            )
        self.quote.refresh_from_db()
        return page.content.decode()

    def test_a_weight_and_an_answer_are_stored_and_sent_in_one_go(self) -> None:
        self.assertContains(self.client.get(self.url), "Email the price")
        page = self.post(**TERMS, **{"lines-0-weight_kg": "45.5"}, answer="send")
        self.assertIn("The price was emailed", page)
        self.statue.refresh_from_db()
        self.assertEqual(self.statue.weight_grams, 45_500)
        self.assertEqual(self.quote.status, Quote.Status.PRICED)

    def test_nothing_is_sent_without_a_choice_or_with_a_figure_missing(self) -> None:
        self.post(delivery_price="180", message="Kerbside")
        self.assertEqual(self.quote.delivery_price, Decimal(180))
        page = self.post(delivery_price="180", answer="send")
        self.assertIn("Nothing was sent.", page)
        self.assertEqual(self.quote.status, Quote.Status.REQUESTED)
        self.assertEqual(len(self.subjects()), 1)
