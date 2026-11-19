from collections.abc import Mapping
from typing import Any

from django.conf import settings
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.utils import timezone

from common.tasks import enqueue_on_commit
from mailer import tasks
from mailer.models import OutboundEmail
from mailer.providers import get_email_provider
from mailer.providers.base import EmailDeliveryError


def send_email(*, to: str, template: str, context: Mapping[str, Any]) -> OutboundEmail:
    """Render an email, log it as queued and queue its delivery after commit.

    Use from any service that emails a customer; it never contacts the provider, so
    it is safe inside a transaction, and a rollback drops both the row and the
    delivery.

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
        subject=" ".join(render_to_string(f"{template}/subject.txt", values).split()),
        body_text=render_to_string(f"{template}/body.txt", values).strip(),
        body_html=_render_html(template=template, context=values),
    )
    enqueue_on_commit(tasks.deliver_email_task, email_id=email.pk)
    return email


def deliver_email(*, email: OutboundEmail) -> OutboundEmail:
    """Send a logged email through the configured provider and record the outcome.

    Use from deliver_email_task, and to retry a failed email; call it outside a
    transaction, because it waits on the provider. An email already sent is left
    alone, so running it twice does not send twice.

    Args:
        email: Queued or failed email to send.

    Returns:
        The email, sent with its provider message id, or failed with the error.
    """
    if email.status == OutboundEmail.Status.SENT:
        return email
    try:
        email.provider_message_id = get_email_provider().send(email=email)
    except EmailDeliveryError as exc:
        email.status = OutboundEmail.Status.FAILED
        email.error = str(exc)
    else:
        email.status = OutboundEmail.Status.SENT
        email.error = ""
        email.sent_at = timezone.now()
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


def _render_html(*, template: str, context: dict[str, Any]) -> str:
    """Render the template's body.html, or return "" when it has none."""
    try:
        return render_to_string(f"{template}/body.html", context)
    except TemplateDoesNotExist:
        return ""
