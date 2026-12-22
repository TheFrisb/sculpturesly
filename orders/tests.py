import re
from io import StringIO
from unittest.mock import Mock, patch

from django.contrib import admin
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import Address, User
from common.testing import page_settings
from discounts.models import Voucher
from mailer.models import OutboundEmail
from notifications.services.summary import notify_daily_summary
from orders.models import Order, OrderEvent
from orders.testing import make_order
from payments.models import Payment


def _count_refunds() -> int:
    with (
        override_settings(DISCORD_WEBHOOK_URL="https://example.com"),
        patch("notifications.services.summary.send_embed") as send_embed,
    ):
        notify_daily_summary(day=timezone.localdate())
    match = re.search(r"(\d+) payments? to refund", str(send_embed.call_args))
    return int(match[1]) if match else 0


class RepeatOrderFillsTests(TestCase):
    def test_completes_rows_of_the_previous_version_and_can_be_repeated(self) -> None:
        order = make_order(email="Anna@Example.com", status=Order.Status.CANCELED)
        by_hand = make_order(status=Order.Status.CANCELED)
        for kind, message in (
            (OrderEvent.Kind.CANCELED, "Not paid in time."),
            (OrderEvent.Kind.NOTE, "Customer returned to checkout; cart given back."),
        ):
            OrderEvent.objects.create(order=order, kind=kind, message=message)
        OutboundEmail.objects.create(to="Anna@Example.com", template="a", subject="b")
        for _ in range(2):
            call_command("repeat_order_fills", stdout=StringIO())
            order.refresh_from_db()
            by_hand.refresh_from_db()
            self.assertEqual(order.email, "anna@example.com")
            self.assertEqual(order.cancel_reason, Order.CancelReason.UNPAID)
            self.assertIsNotNone(order.cart_restored_at)
            self.assertEqual(by_hand.cancel_reason, "")
            self.assertEqual(OutboundEmail.objects.get().to, "anna@example.com")


@page_settings
class AdminTests(TestCase):
    def setUp(self) -> None:
        self.staff = User.objects.create_superuser("staff", "staff@example.com", "x")
        self.client.force_login(self.staff)

    def test_edited_emails_are_stored_in_lowercase(self) -> None:
        request = RequestFactory().get("/")
        request.user = self.staff
        for model in (Order, User, Voucher):
            with self.subTest(model=model.__name__):
                form = admin.site.get_model_admin(model).get_form(request, model())
                email = form.base_fields["email"].clean(" New.Address@Example.com")
                self.assertEqual(email, "new.address@example.com")

    def test_needs_refund_lists_a_mismatch_until_refunded_in_full(self) -> None:
        Status = Payment.Status
        order = make_order()
        paid_order = make_order(payment_status=Order.PaymentStatus.PARTIALLY_REFUNDED)
        payment = Payment.objects.create(
            order=order, provider="dummy", currency="EUR", amount=10, paid_amount=8
        )
        Payment.objects.create(
            order=paid_order,
            provider="dummy",
            status=Status.PARTIALLY_REFUNDED,
            currency="EUR",
            amount=10,
            paid_amount=10,
        )
        url = reverse("admin:payments_payment_changelist")
        for status, listed in (
            (Status.PARTIALLY_PAID, [payment]),
            (Status.PARTIALLY_REFUNDED, [payment]),
            (Status.REFUNDED, []),
        ):
            with self.subTest(status=status):
                Payment.objects.filter(pk=payment.pk).update(status=status)
                page = self.client.get(url, {"needs_refund": "yes"})
                self.assertEqual(list(page.context["cl"].result_list), listed)
                self.assertEqual(_count_refunds(), len(listed))

    def test_a_saved_address_picked_for_an_order_is_copied(self) -> None:
        saved = Address.objects.create(
            user=self.staff,
            first_name="Anna",
            last_name="Smit",
            street_address_1="Keizersgracht 1",
            postal_code="1015 BA",
            city="Amsterdam",
            country="NL",
        )
        order = make_order()
        order.shipping_address = order.billing_address = saved
        request = RequestFactory().post("/")
        request.user = self.staff
        form = Mock(changed_data=["shipping_address", "billing_address"])
        admin.site.get_model_admin(Order).save_model(request, order, form, change=True)
        order.refresh_from_db()
        copy = order.shipping_address
        assert copy is not None
        self.assertNotEqual(copy, saved)
        self.assertIsNone(copy.user)
        self.assertEqual(copy.street_address_1, "Keizersgracht 1")
        self.assertEqual(order.billing_address, copy)
