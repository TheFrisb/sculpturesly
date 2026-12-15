from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from mailer.models import OutboundEmail


class EmailDeliveryError(Exception):
    """Failure to send an email; its text is stored on the email.

    is_transient marks a failure worth retrying, such as a timeout or a provider
    outage. Otherwise the failure is permanent.
    """

    def __init__(self, message: str, *, is_transient: bool = False) -> None:
        super().__init__(message)
        self.is_transient = is_transient


class EmailWebhookError(Exception):
    """Webhook with a missing or wrong secret, or an unreadable body."""


@dataclass(frozen=True, slots=True)
class DeliveryNotice:
    """Provider report about an email it had accepted.

    status is OutboundEmail.Status.BOUNCED or COMPLAINED. is_address_lost is set when
    the provider has stopped sending to the address.
    """

    message_id: str
    status: OutboundEmail.Status
    reason: str
    is_address_lost: bool


class EmailProvider(Protocol):
    """Email provider contract; get_email_provider instantiates it with no arguments."""

    def send(self, *, email: OutboundEmail) -> str:
        """Submit the stored email to the provider for delivery.

        Returns:
            The provider's message id, which later delivery notices refer to.

        Raises:
            EmailDeliveryError: when the provider refuses the email or cannot be
                reached.
        """
        ...

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> DeliveryNotice | None:
        """Verify a webhook's secret and parse the notice it carries.

        Args:
            payload: Raw request body.

        Returns:
            The notice, or None for an event that needs no action, such as a
            delayed delivery or an automatic reply.

        Raises:
            EmailWebhookError: when the secret is missing or wrong, or the body
                cannot be read.
        """
        ...
