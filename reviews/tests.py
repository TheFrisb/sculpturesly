from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from orders.models import Fulfillment, Order
from orders.testing import make_order
from reviews.models import ReviewInvite
from reviews.services import send_due_review_invites
from suppliers.models import Supplier


class ReviewInviteSweepTests(TestCase):
    def test_an_invite_that_cannot_be_sent_does_not_stop_the_others(self) -> None:
        supplier = Supplier.objects.create(name="S", slug="s", code="S")
        orders = []
        for _ in range(3):
            order = make_order(
                status=Order.Status.FULFILLED, payment_status=Order.PaymentStatus.PAID
            )
            Fulfillment.objects.create(
                order=order,
                supplier=supplier,
                status=Fulfillment.Status.SHIPPED,
                shipped_at=timezone.now() - timedelta(days=15),
            )
            orders.append(order)

        def send(*, order: Order) -> ReviewInvite | None:
            if order == orders[1]:
                raise ValueError("no template")
            return ReviewInvite.objects.create(order=order, token=str(order.pk))

        with (
            patch("reviews.services.send_review_invite", send),
            self.assertLogs("reviews.services", "ERROR") as logs,
        ):
            self.assertEqual(send_due_review_invites(), 2)
        self.assertFalse(ReviewInvite.objects.filter(order=orders[1]).exists())
        self.assertIn(f"review invite of order {orders[1].pk}", logs.output[0])
