from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from common.testing import page_settings
from newsletter.models import Subscriber
from newsletter.services import remove_subscriber, unsubscribe


@page_settings
class SubscriberLogTests(TestCase):
    def make_subscriber(self, name: str) -> Subscriber:
        return Subscriber.objects.create(
            email=f"{name}@example.com", token=name, confirmed_at=timezone.now()
        )

    def test_a_subscriber_who_leaves_is_named_by_id(self) -> None:
        for name, leave, message in (
            ("anna", lambda: unsubscribe(token="anna"), "unsubscribed"),
            (
                "ben",
                lambda: remove_subscriber(email=" Ben@example.com"),
                "removed by address",
            ),
        ):
            with self.subTest(name=name):
                subscriber = self.make_subscriber(name)
                with self.assertLogs("newsletter.services", "INFO") as logs:
                    leave()
                self.assertFalse(Subscriber.objects.exists())
                self.assertEqual(
                    logs.records[0].getMessage(),
                    f"Newsletter subscriber {subscriber.pk} {message}",
                )
                with self.assertNoLogs("newsletter.services"):
                    leave()

    def test_an_export_names_who_took_the_addresses(self) -> None:
        staff = User.objects.create_superuser("staff", "staff@example.com", "x")
        self.client.force_login(staff)
        subscriber = self.make_subscriber("anna")
        with self.assertLogs("newsletter.admin", "INFO") as logs:
            response = self.client.post(
                reverse("admin:newsletter_subscriber_changelist"),
                {"action": "export_confirmed", "_selected_action": [subscriber.pk]},
            )
        self.assertContains(response, "anna@example.com")
        self.assertEqual(
            logs.records[0].getMessage(),
            f"User {staff.pk} exported 1 newsletter address(es)",
        )
