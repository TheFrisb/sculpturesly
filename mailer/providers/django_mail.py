from collections.abc import Mapping
from email.utils import make_msgid
from smtplib import SMTPException, SMTPRecipientsRefused

from django.core.mail import EmailMultiAlternatives
from django.core.mail.utils import DNS_NAME

from mailer.models import OutboundEmail
from mailer.providers.base import (
    DeliveryNotice,
    EmailDeliveryError,
    EmailWebhookError,
)


class DjangoMailProvider:
    """Email provider using Django's mail framework and the EMAIL_BACKEND transport."""

    def send(self, *, email: OutboundEmail) -> str:
        """Send the email from DEFAULT_FROM_EMAIL and return its Message-ID header.

        Raises:
            EmailDeliveryError: when the mail server refuses the email or cannot be
                reached; transient unless the recipient was refused.
        """
        message_id = make_msgid(domain=DNS_NAME)
        message = EmailMultiAlternatives(
            subject=email.subject,
            body=email.body_text,
            to=[email.to],
            headers={"Message-ID": message_id},
        )
        if email.body_html:
            message.attach_alternative(email.body_html, "text/html")
        try:
            message.send()
        except (SMTPException, OSError) as exc:
            raise EmailDeliveryError(
                f"{type(exc).__name__}: {exc}",
                is_transient=not isinstance(exc, SMTPRecipientsRefused),
            ) from exc
        return message_id

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> DeliveryNotice | None:
        """Reject every webhook, since mail servers send none.

        Raises:
            EmailWebhookError: always.
        """
        raise EmailWebhookError("This provider takes no webhooks.")
