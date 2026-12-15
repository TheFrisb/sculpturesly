from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.exceptions import EmailConfirmationInvalidError, WrongPasswordError
from accounts.models import EmailConfirmation, User
from accounts.services import (
    confirm_email,
    delete_unconfirmed_users,
    register_user,
    request_email_change,
)
from common.testing import page_settings
from mailer.models import OutboundEmail
from mailer.services import send_email
from orders.models import Order

EMAIL = "anna@example.com"
FIRST_PASSWORD = "first-bronze-heron"
OWN_PASSWORD = "second-marble-stag"


def make_order(*, email: str, user: User | None = None) -> Order:
    return Order.objects.create(
        email=email, user=user, currency="EUR", subtotal=10, shipping_price=0, total=10
    )


@page_settings
class ConfirmEmailTests(TestCase):
    def setUp(self) -> None:
        self.user = register_user(email=EMAIL, password=FIRST_PASSWORD)
        self.token = EmailConfirmation.objects.get(user=self.user).token
        self.url = reverse("accounts:email-verify", args=[self.token])

    def test_second_sign_up_does_not_switch_on_the_first_password(self) -> None:
        order = make_order(email=EMAIL)
        self.client.post(
            reverse("accounts:create"),
            {
                "first_name": "Anna",
                "last_name": "Smit",
                "email": EMAIL,
                "password": OWN_PASSWORD,
            },
        )
        response = self.client.post(self.url, {"current_password": OWN_PASSWORD})
        self.assertContains(response, "this account&#x27;s password")
        self.user.refresh_from_db()
        order.refresh_from_db()
        self.assertIsNone(self.user.email_verified_at)
        self.assertIsNone(order.user)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_email_asks_for_the_password(self) -> None:
        self.assertIn("enter your password", OutboundEmail.objects.get().body_text)

    def test_post_without_a_password_confirms_nothing(self) -> None:
        self.client.post(self.url, {"unrelated": "1"})
        self.user.refresh_from_db()
        self.assertIsNone(self.user.email_verified_at)

    def test_right_password_confirms_signs_in_and_claims_orders(self) -> None:
        order = make_order(email=EMAIL)
        response = self.client.post(self.url, {"current_password": FIRST_PASSWORD})
        self.assertContains(response, "confirmed.")
        self.user.refresh_from_db()
        order.refresh_from_db()
        self.assertIsNotNone(self.user.email_verified_at)
        self.assertEqual(order.user, self.user)
        self.assertEqual(self.client.session["_auth_user_id"], str(self.user.pk))

    def test_get_asks_and_expired_or_unknown_links_say_so(self) -> None:
        self.assertContains(self.client.get(self.url), 'name="current_password"')
        EmailConfirmation.objects.update(expires_at=timezone.now())
        data = {"current_password": FIRST_PASSWORD}
        self.assertContains(self.client.post(self.url, data), "Send a new link")
        EmailConfirmation.objects.all().delete()
        self.assertContains(self.client.post(self.url, data), "is not valid")

    def test_email_change_needs_the_password_too(self) -> None:
        confirm_email(token=self.token, password=FIRST_PASSWORD)
        confirmation = request_email_change(
            user=User.objects.get(pk=self.user.pk),
            email="victim@example.com",
            current_password=FIRST_PASSWORD,
        )
        with self.assertRaises(WrongPasswordError):
            confirm_email(token=confirmation.token, password=OWN_PASSWORD)
        user = confirm_email(token=confirmation.token, password=FIRST_PASSWORD)
        self.assertEqual(user.email, "victim@example.com")

    def test_inactive_account_cannot_be_confirmed(self) -> None:
        User.objects.update(is_active=False)
        with self.assertRaises(EmailConfirmationInvalidError):
            confirm_email(token=self.token, password=FIRST_PASSWORD)


class DeleteUnconfirmedUsersTests(TestCase):
    def setUp(self) -> None:
        self.user = register_user(email=EMAIL, password=FIRST_PASSWORD)
        User.objects.update(created_at=timezone.now() - timedelta(days=4))

    def expire_link(self, *, hours_ago: int) -> None:
        EmailConfirmation.objects.update(
            expires_at=timezone.now() - timedelta(hours=hours_ago)
        )

    def test_keeps_an_account_whose_link_is_valid_or_just_expired(self) -> None:
        self.assertEqual(delete_unconfirmed_users(), 0)
        self.expire_link(hours_ago=23)
        self.assertEqual(delete_unconfirmed_users(), 0)

    def test_deletes_a_stale_account_and_only_its_account_emails(self) -> None:
        self.expire_link(hours_ago=25)
        send_email(
            to=EMAIL,
            template="accounts/emails/account_exists",
            context={"user": self.user},
        )
        OutboundEmail.objects.create(
            to=EMAIL, template="orders/emails/order_confirmation", subject="Order"
        )
        self.assertEqual(delete_unconfirmed_users(), 1)
        self.assertFalse(User.objects.exists())
        self.assertEqual(
            list(OutboundEmail.objects.values_list("template", flat=True)),
            ["orders/emails/order_confirmation"],
        )

    def test_keeps_confirmed_staff_and_ordering_accounts(self) -> None:
        self.expire_link(hours_ago=25)
        order = make_order(email=EMAIL, user=self.user)
        self.assertEqual(delete_unconfirmed_users(), 0)
        order.delete()
        User.objects.update(is_staff=True)
        self.assertEqual(delete_unconfirmed_users(), 0)
        User.objects.update(is_staff=False, email_verified_at=timezone.now())
        self.assertEqual(delete_unconfirmed_users(), 0)
