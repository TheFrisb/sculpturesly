from email.utils import make_msgid
from smtplib import SMTPException

from django.core.mail import EmailMultiAlternatives
from django.core.mail.utils import DNS_NAME

from mailer.models import OutboundEmail
from mailer.providers.base import EmailDeliveryError


class DjangoMailProvider:
    """Sends through Django's mail framework, so EMAIL_BACKEND picks the transport."""

    def send(self, *, email: OutboundEmail) -> str:
        """Send the email from DEFAULT_FROM_EMAIL and return its Message-ID header.

        Raises:
            EmailDeliveryError: when the mail server refuses or cannot be reached.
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
            raise EmailDeliveryError(f"{type(exc).__name__}: {exc}") from exc
        return message_id
