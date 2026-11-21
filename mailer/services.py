import logging
from collections.abc import Mapping
from typing import Any

from django.conf import settings
from django.db import transaction
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.utils import timezone

from common.tasks import enqueue_on_commit
from mailer import tasks
from mailer.models import OutboundEmail
from mailer.providers import get_email_provider
from mailer.providers.base import DeliveryNotice, EmailDeliveryError
from notifications.services import notify_email_undelivered

logger = logging.getLogger(__name__)

SUBJECT_LENGTH = 255


def send_email(*, to: str, template: str, context: Mapping[str, Any]) -> OutboundEmail:
    """Render an email, log it as queued and queue its delivery after commit.

    Args:
        to: Recipient address.
        template: Template directory holding subject.txt, body.txt and optionally
            body.html, such as "accounts/emails/confirm_email"; body.html extends
            mailer/base.html.
        context: Template context shared by the three templates; site_url is
            added, so links and images can be made absolute.

    Returns:
        The queued email.

    Raises:
        TemplateDoesNotExist: when subject.txt or body.txt is missing.
    """
    values = {"site_url": settings.SITE_URL, **context}
    email = OutboundEmail.objects.create(
        to=to,
        template=template,
        subject=" ".join(render_to_string(f"{template}/subject.txt", values).split())[
            :SUBJECT_LENGTH
        ],
        body_text=render_to_string(f"{template}/body.txt", values).strip(),
        body_html=_render_html(template=template, context=values),
    )
    enqueue_on_commit(tasks.deliver_email_task, email_id=email.pk)
    return email


def deliver_email(*, email: OutboundEmail) -> OutboundEmail:
    """Send a logged email through the configured provider and record the outcome.

    Only a queued or failed email is sent, so running it twice does not send
    twice and a bounced email is not sent again.

    Args:
        email: Queued or failed email to send.

    Returns:
        The email, sent with its provider message id, or failed with the error.
    """
    if email.status not in (OutboundEmail.Status.QUEUED, OutboundEmail.Status.FAILED):
        return email
    try:
        email.provider_message_id = get_email_provider().send(email=email)
    except EmailDeliveryError as exc:
        email.status = OutboundEmail.Status.FAILED
        email.error = str(exc)
        logger.error("Email %s (%s) not sent: %s", email.pk, email.template, exc)
    else:
        email.status = OutboundEmail.Status.SENT
        email.error = ""
        email.sent_at = timezone.now()
        logger.info(
            "Email %s (%s) sent as %s",
            email.pk,
            email.template,
            email.provider_message_id,
        )
    email.save(
        update_fields=[
            "status",
            "provider_message_id",
            "error",
            "sent_at",
            "last_updated_at",
        ]
    )
    return email


def record_delivery_notice(*, notice: DeliveryNotice) -> OutboundEmail | None:
    """Mark the email a provider's notice is about as bounced or complained about.

    The provider's reason is stored as the email's error and the Discord channel
    is told. A notice received again changes nothing.

    Args:
        notice: Notice read by the provider's parse_webhook.

    Returns:
        The email, or None when no logged email has the notice's message id.
    """
    with transaction.atomic():
        email = (
            OutboundEmail.objects.select_for_update()
            .filter(provider_message_id=notice.message_id)
            .first()
        )
        if email is None:
            logger.info(
                "Delivery notice (%s) for an unknown message: %s",
                notice.status,
                notice.message_id,
            )
            return None
        if email.status == notice.status:
            return email
        email.status = notice.status
        email.error = notice.reason
        email.save(update_fields=["status", "error", "last_updated_at"])
        notify_email_undelivered(email=email)
        logger.warning(
            "Email %s (%s) %s: %s",
            email.pk,
            email.template,
            email.status,
            email.error,
        )
    return email


def _render_html(*, template: str, context: dict[str, Any]) -> str:
    """Render the template's body.html, or return "" when it has none."""
    try:
        return render_to_string(f"{template}/body.html", context)
    except TemplateDoesNotExist:
        return ""
