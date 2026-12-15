from datetime import timedelta

from django.utils import timezone

from common.emails import normalize_email
from mailer.models import OutboundEmail
from notifications.discord import ORANGE, RED, link
from notifications.services.base import (
    admin_url,
    list_url,
    order_url,
    send_embed,
    when_on,
)
from orders.models import Order

ORDER_EMAILS = "orders/emails/"
EMAIL_FAILURE_QUIET = timedelta(hours=1)


@when_on
def notify_email_undelivered(*, email: OutboundEmail) -> None:
    """Notify Discord that an email bounced or was reported as spam.

    Includes the template name and the provider's reason, never the recipient.

    Args:
        email: A bounced or complained-about email.
    """
    is_complaint = email.status == OutboundEmail.Status.COMPLAINED
    send_embed(
        title="Email reported as spam" if is_complaint else "Email bounced",
        color=RED if is_complaint else ORANGE,
        fields={
            "Email": email.template.rpartition("/")[2],
            "Reason": email.error,
            "Order": _email_order(email=email),
        },
        url=admin_url("admin:mailer_outboundemail_change", email.pk),
    )


@when_on
def notify_email_failed(*, email: OutboundEmail) -> None:
    """Notify Discord that an email failed and will not be retried.

    Never includes the recipient or the provider's error, which can hold the address.
    Skipped when another email of the same template failed within EMAIL_FAILURE_QUIET.

    Args:
        email: A failed email with no retry left.
    """
    told = OutboundEmail.objects.filter(
        status=OutboundEmail.Status.FAILED,
        retry_at=None,
        template=email.template,
        last_updated_at__gte=timezone.now() - EMAIL_FAILURE_QUIET,
    ).exclude(pk=email.pk)
    if told.exists():
        return
    send_embed(
        title=f"Email not sent: {email.template.rpartition('/')[2]}",
        color=RED,
        description="Its page in the admin has the reason. Once that is fixed, "
        'send it with "Send again". Others of its kind that fail within the hour '
        "are not told one by one.",
        fields={
            "Attempts": email.attempts,
            "Order": _email_order(email=email),
            "All failed": link(
                label="Open the list",
                url=list_url(
                    "admin:mailer_outboundemail_changelist",
                    f"status__exact={OutboundEmail.Status.FAILED}",
                ),
            ),
        },
        url=admin_url("admin:mailer_outboundemail_change", email.pk),
    )


def _email_order(*, email: OutboundEmail) -> str:
    """Return a link to the order an order email was about, or "".

    The email log does not store the order, so this is the recipient's latest order.
    """
    if not email.template.startswith(ORDER_EMAILS):
        return ""
    order = (
        Order.objects.filter(email=normalize_email(email.to)).order_by("-pk").first()
    )
    return link(label=f"Order {order}", url=order_url(order.pk)) if order else ""
