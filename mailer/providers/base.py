from typing import Protocol

from mailer.models import OutboundEmail


class EmailDeliveryError(Exception):
    """A provider could not send an email; its text is stored on the email."""


class EmailProvider(Protocol):
    """Email provider contract; get_email_provider instantiates it with no arguments."""

    def send(self, *, email: OutboundEmail) -> str:
        """Hand the email to the provider for delivery.

        Args:
            email: Rendered email to send as it is stored.

        Returns:
            The provider's id for the message, kept for tracing a delivery.

        Raises:
            EmailDeliveryError: when the provider refuses or cannot be reached;
                deliver_email stores it on the email.
        """
        ...
