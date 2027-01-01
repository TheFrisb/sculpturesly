import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.utils import timezone

from common.emails import normalize_email
from common.tasks import enqueue_on_commit, retry_at
from mailer import tasks
from mailer.models import OutboundEmail
from mailer.providers import get_email_provider
from mailer.providers.base import DeliveryNotice, EmailDeliveryError
from notifications.services import notify_email_failed, notify_email_undelivered

logger = logging.getLogger(__name__)

SUBJECT_LENGTH = 255
MAX_DELIVERY_ATTEMPTS = 8
STALE_QUEUED_MINUTES = 10
STALE_QUEUED_MAX_AGE = timedelta(hours=24)
TOO_OLD_ERROR = (
    "Not sent within a day of being made; send it again if it still matters."
)
REDELIVERY_BATCH = 100
FAILURE_ALERT_QUIET = timedelta(hours=1)
SENDABLE_STATUSES = (OutboundEmail.Status.QUEUED, OutboundEmail.Status.FAILED)
ERASED_BODY = "Erased."


def send_email(
    *,
    to: str,
    template: str,
    context: Mapping[str, Any],
    is_sensitive: bool = False,
) -> OutboundEmail:
    """Render an email, store it as queued and enqueue its delivery after commit.

    Args:
        template: Template directory holding subject.txt, body.txt and body.html,
            such as "accounts/emails/confirm_email"; body.html extends
            mailer/base.html. When a part of the HTML is missing, the email goes out
            as text only and an error is logged.
        context: Context shared by the templates; site_url is added for absolute
            links.
        is_sensitive: Whether the email holds a one-time link, such as a password
            reset; its body is erased from the log once it is sent.

    Raises:
        TemplateDoesNotExist: when subject.txt or body.txt is missing.
    """
    values = {"site_url": settings.SITE_URL, **context}
    subject = " ".join(render_to_string(f"{template}/subject.txt", values).split())
    email = OutboundEmail.objects.create(
        to=normalize_email(to),
        template=template,
        subject=subject[:SUBJECT_LENGTH],
        body_text=render_to_string(f"{template}/body.txt", values).strip(),
        body_html=_render_html(
            template=template, context={**values, "email_subject": subject}
        ),
        is_sensitive=is_sensitive,
    )
    enqueue_on_commit(tasks.deliver_email_task, email_id=email.pk)
    return email


def deliver_email(*, email: OutboundEmail) -> OutboundEmail:
    """Send a logged email through the configured provider and record the outcome.

    Only a queued or failed email whose body is not erased is sent; any other is
    returned unchanged. A conditional update claims the email by marking it queued with
    retry_at STALE_QUEUED_MINUTES ahead; until then no other caller can claim it, which
    prevents a double send. redeliver_due_emails recovers an email whose worker stopped
    mid-send.

    A transient failure sets retry_at with exponential backoff, up to
    MAX_DELIVERY_ATTEMPTS attempts. A permanent or unexpected failure, or the last
    attempt, clears retry_at and notifies Discord, at most once per template every
    FAILURE_ALERT_QUIET; the email then needs a manual resend. The body of a sensitive
    email is erased once it is sent.

    Returns:
        The email, sent with its provider message id, failed with the error, or
        unchanged when it was not sent.
    """
    if email.status not in SENDABLE_STATUSES or email.body_text == ERASED_BODY:
        return email
    now = timezone.now()
    claimed = (
        OutboundEmail.objects.filter(
            pk=email.pk, status__in=SENDABLE_STATUSES, attempts=email.attempts
        )
        .exclude(status=OutboundEmail.Status.QUEUED, retry_at__gt=now)
        .update(
            status=OutboundEmail.Status.QUEUED,
            attempts=F("attempts") + 1,
            retry_at=now + timedelta(minutes=STALE_QUEUED_MINUTES),
            last_updated_at=now,
        )
    )
    if not claimed:
        return email
    email.attempts += 1
    email.retry_at = None
    try:
        email.provider_message_id = get_email_provider().send(email=email)
    except Exception as exc:
        if not isinstance(exc, EmailDeliveryError):
            logger.exception(
                "Email %s (%s) failed unexpectedly", email.pk, email.template
            )
            exc = EmailDeliveryError(type(exc).__name__)
        email.status = OutboundEmail.Status.FAILED
        email.error = str(exc)
        if exc.is_transient and email.attempts < MAX_DELIVERY_ATTEMPTS:
            email.retry_at = retry_at(attempt=email.attempts)
            logger.warning(
                "Email %s (%s) not sent on attempt %s, tried again at %s: %s",
                email.pk,
                email.template,
                email.attempts,
                email.retry_at.isoformat(timespec="minutes"),
                exc,
            )
        else:
            if not _was_failure_alerted(template=email.template):
                notify_email_failed(email=email)
                email.failure_alerted_at = timezone.now()
            logger.error(
                "Email %s (%s) not sent on attempt %s: %s",
                email.pk,
                email.template,
                email.attempts,
                exc,
                extra={"discord": False},
            )
    else:
        email.status = OutboundEmail.Status.SENT
        email.error = ""
        email.sent_at = timezone.now()
        if email.is_sensitive:
            email.body_text, email.body_html = ERASED_BODY, ""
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
            "retry_at",
            "failure_alerted_at",
            "body_text",
            "body_html",
            "last_updated_at",
        ]
    )
    return email


def was_sent_recently(*, to: str, template: str, minutes: int) -> bool:
    """Return whether an email from template to the address was created recently.

    Counts emails of any delivery status, including queued and failed ones.

    Args:
        to: Recipient address, compared case-insensitively.
        template: Template directory the email was rendered from.
        minutes: Length of the window, in minutes before now.
    """
    return OutboundEmail.objects.filter(
        to=normalize_email(to),
        template=template,
        created_at__gte=timezone.now() - timedelta(minutes=minutes),
    ).exists()


def erase_old_email_bodies() -> int:
    """Erase the bodies of emails older than EMAIL_BODY_RETENTION_DAYS.

    Bodies hold personal data such as names and addresses. The subject, recipient,
    template and delivery record are kept. An erased email is never sent again.

    Returns:
        The number of emails erased.
    """
    cutoff = timezone.now() - timedelta(days=settings.EMAIL_BODY_RETENTION_DAYS)
    count = (
        OutboundEmail.objects.filter(created_at__lt=cutoff)
        .exclude(body_text=ERASED_BODY)
        .update(body_text=ERASED_BODY, body_html="", last_updated_at=timezone.now())
    )
    if count:
        logger.info("Erased the bodies of %s email(s)", count)
    return count


def delete_emails_to(*, address: str, template_prefix: str = "") -> int:
    """Delete the log of the emails sent to an address.

    Args:
        address: Recipient address, compared case-insensitively.
        template_prefix: Delete only emails whose template starts with this, such as
            "accounts/emails/"; every email when empty.

    Returns:
        The number of emails deleted.
    """
    count, _ = OutboundEmail.objects.filter(
        to=normalize_email(address), template__startswith=template_prefix
    ).delete()
    return count


def redeliver_due_emails() -> int:
    """Send emails whose delivery task was lost or whose retry is due.

    Covers queued emails not updated for STALE_QUEUED_MINUTES and failed emails past
    their retry_at, at most REDELIVERY_BATCH per call, oldest first. A stale queued
    email created more than STALE_QUEUED_MAX_AGE ago is marked failed without a retry
    instead, and needs a manual resend from the admin.

    Returns:
        The number of emails sent.
    """
    now = timezone.now()
    expired = OutboundEmail.objects.filter(
        status=OutboundEmail.Status.QUEUED,
        last_updated_at__lt=now - timedelta(minutes=STALE_QUEUED_MINUTES),
        created_at__lt=now - STALE_QUEUED_MAX_AGE,
    ).update(
        status=OutboundEmail.Status.FAILED,
        error=TOO_OLD_ERROR,
        retry_at=None,
        last_updated_at=now,
    )
    if expired:
        logger.warning("Marked %s email(s) failed as too old to send", expired)
    due = OutboundEmail.objects.filter(
        Q(
            status=OutboundEmail.Status.QUEUED,
            last_updated_at__lt=now - timedelta(minutes=STALE_QUEUED_MINUTES),
            created_at__gte=now - STALE_QUEUED_MAX_AGE,
        )
        | Q(status=OutboundEmail.Status.FAILED, retry_at__lte=now)
    ).order_by("pk")[:REDELIVERY_BATCH]
    sent = sum(
        deliver_email(email=email).status == OutboundEmail.Status.SENT for email in due
    )
    if sent:
        logger.info("Redelivered %s email(s)", sent)
    return sent


def record_delivery_notice(*, notice: DeliveryNotice) -> OutboundEmail | None:
    """Mark the email of a provider's notice as bounced or complained about.

    Stores the provider's reason as the email's error and notifies Discord.
    Idempotent for a repeated notice.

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
    """Render the template's body.html, or log that a part is missing and return ""."""
    try:
        return render_to_string(f"{template}/body.html", context)
    except TemplateDoesNotExist as exc:
        logger.error("Email %s goes out as text only: %s is missing", template, exc)
        return ""


def _was_failure_alerted(*, template: str) -> bool:
    """Return whether a failure of the template was alerted in FAILURE_ALERT_QUIET."""
    return OutboundEmail.objects.filter(
        template=template,
        failure_alerted_at__gte=timezone.now() - FAILURE_ALERT_QUIET,
    ).exists()
