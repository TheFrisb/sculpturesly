import json
import secrets
from base64 import b64decode
from collections.abc import Mapping

from django.conf import settings

from common.http import OutboundError, post_json
from mailer.models import OutboundEmail
from mailer.providers.base import (
    DeliveryNotice,
    EmailDeliveryError,
    EmailWebhookError,
)

API_URL = "https://api.postmarkapp.com/email"
TIMEOUT_SECONDS = 15
BOUNCE_RECORD = "Bounce"
COMPLAINT_RECORD = "SpamComplaint"
HARMLESS_BOUNCES = frozenset(
    {"Transient", "AutoResponder", "AddressChange", "Subscribe", "Unsubscribe"}
)


class PostmarkProvider:
    def send(self, *, email: OutboundEmail) -> str:
        """Send the email from DEFAULT_FROM_EMAIL and return Postmark's MessageID.

        Uses POSTMARK_MESSAGE_STREAM and tags the email with the last segment of its
        template name, such as order_confirmation.

        Raises:
            EmailDeliveryError: when Postmark refuses the email, returns an
                unreadable response or cannot be reached; transient for a rate
                limit, a server error or a connection failure.
        """
        message = {
            "From": settings.DEFAULT_FROM_EMAIL,
            "To": email.to,
            "Subject": email.subject,
            "TextBody": email.body_text,
            "MessageStream": settings.POSTMARK_MESSAGE_STREAM,
            "Tag": email.template.rpartition("/")[2],
        }
        if email.body_html:
            message["HtmlBody"] = email.body_html
        try:
            answer = post_json(
                API_URL,
                payload=message,
                service="Postmark",
                headers={
                    "Accept": "application/json",
                    "X-Postmark-Server-Token": settings.POSTMARK_SERVER_TOKEN,
                },
                timeout=TIMEOUT_SECONDS,
            )
            return json.loads(answer)["MessageID"]
        except OutboundError as exc:
            raise EmailDeliveryError(str(exc), is_transient=exc.is_transient) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise EmailDeliveryError(f"{type(exc).__name__}: {exc}") from exc

    def parse_webhook(
        self, *, payload: bytes, headers: Mapping[str, str]
    ) -> DeliveryNotice | None:
        """Parse a Postmark bounce or spam complaint sent with Basic authentication.

        The password must be POSTMARK_WEBHOOK_SECRET; the user name is ignored.
        Returns None for harmless bounces, such as delays and automatic replies, and
        for other event types.

        Raises:
            EmailWebhookError: when the password is missing or wrong, no secret is
                set, or the body is not a Postmark event.
        """
        if not _is_authorized(headers):
            raise EmailWebhookError("The webhook secret is missing or wrong.")
        try:
            event = json.loads(payload)
            record = event["RecordType"]
            if record not in (BOUNCE_RECORD, COMPLAINT_RECORD) or (
                event["Type"] in HARMLESS_BOUNCES
            ):
                return None
            return DeliveryNotice(
                message_id=event["MessageID"],
                status=(
                    OutboundEmail.Status.COMPLAINED
                    if record == COMPLAINT_RECORD
                    else OutboundEmail.Status.BOUNCED
                ),
                reason=f"{event['Name']}: {event['Description']}",
                is_address_lost=bool(event["Inactive"]),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise EmailWebhookError(f"{type(exc).__name__}: {exc}") from exc


def _is_authorized(headers: Mapping[str, str]) -> bool:
    """Return whether the Basic authentication password is the webhook secret."""
    secret = settings.POSTMARK_WEBHOOK_SECRET
    scheme, _, encoded = headers.get("Authorization", "").partition(" ")
    if not secret or scheme.lower() != "basic":
        return False
    try:
        password = b64decode(encoded, validate=True).partition(b":")[2]
    except ValueError:
        return False
    return secrets.compare_digest(password, secret.encode())
