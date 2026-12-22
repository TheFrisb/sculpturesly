from typing import Any
from unittest.mock import patch

from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from common.testing import page_settings
from mailer.models import OutboundEmail
from mailer.services import ERASED_BODY, send_email


class SendEmailTests(TestCase):
    def test_an_email_whose_html_misses_a_part_goes_out_as_text(self) -> None:
        def render(name: str, context: dict[str, Any]) -> str:
            if name.endswith("body.html"):
                raise TemplateDoesNotExist("mailer/partials/gone.html")
            return render_to_string(name, context)

        with (
            patch("mailer.services.render_to_string", render),
            self.assertLogs("mailer.services", "ERROR") as logs,
        ):
            email = send_email(
                to="anna@example.com",
                template="accounts/emails/account_exists",
                context={"user": User(first_name="Anna")},
            )
        self.assertEqual(email.body_html, "")
        self.assertIn("Anna", email.body_text)
        self.assertIn("mailer/partials/gone.html is missing", logs.output[0])


@page_settings
class SendAgainTests(TestCase):
    def test_failed_emails_are_queued_unless_their_text_was_erased(self) -> None:
        self.client.force_login(
            User.objects.create_superuser("staff", "staff@example.com", "x")
        )
        Status = OutboundEmail.Status
        failed, *others = (
            OutboundEmail.objects.create(
                to="anna@example.com",
                template="a",
                subject="Hello",
                body_text=body,
                status=status,
            )
            for body, status in (
                ("Hello", Status.FAILED),
                (ERASED_BODY, Status.FAILED),
                ("Hello", Status.SENT),
            )
        )
        with (
            patch("mailer.admin.deliver_email_task") as task,
            self.captureOnCommitCallbacks(execute=True),
        ):
            page = self.client.post(
                reverse("admin:mailer_outboundemail_changelist"),
                {
                    "action": "send_again",
                    "_selected_action": [email.pk for email in (failed, *others)],
                },
                follow=True,
            )
        task.enqueue.assert_called_once_with(email_id=failed.pk)
        failed.refresh_from_db()
        self.assertIsNotNone(failed.retry_at)
        self.assertContains(page, "Queued 1 failed email(s). The text of 1 was erased")
