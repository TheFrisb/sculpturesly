from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from mailer.models import OutboundEmail


class EmailDeliveryError(Exception):
    """A provider could not send an email; its text is stored on the email.

    is_transient says the failure may pass, such as a timeout or the provider
    being down, so the email is tried again later; otherwise the provider refused
    the email itself.
    """

    def __init__(self, message: str, *, is_transient: bool = False) -> None:
        super().__init__(message)
        self.is_transient = is_transient


class EmailWebhookError(Exception):
    """A webhook does not carry the provider's secret, or cannot be read."""


@dataclass(frozen=True, slots=True)
class DeliveryNotice:
    """What a provider reports about an email after accepting it.

    status is OutboundEmail.Status.BOUNCED or COMPLAINED. is_address_lost says
    the provider stopped sending to the address.
    """

    message_id: str
    status: OutboundEmail.Status
    reason: str
    is_address_lost: bool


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

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> DeliveryNotice | None:
        """Check a webhook's secret and read the notice it carries.

        Args:
            payload: Raw request body.
            headers: Request headers.

        Returns:
            The notice, or None for an event that changes nothing, such as a
            delayed delivery or an automatic reply.

        Raises:
            EmailWebhookError: when the secret is missing or wrong, or the body
                cannot be read.
        """
        ...
