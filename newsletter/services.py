import logging
import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from mailer.services import count_sent_recently, send_email
from newsletter.exceptions import (
    StockAlertLimitError,
    StockAlertLinkInvalidError,
    SubscriptionLinkInvalidError,
)
from newsletter.models import StockAlert, Subscriber
from notifications.services import notify_subscriber_confirmed

logger = logging.getLogger(__name__)

RESEND_INTERVAL = timedelta(minutes=10)
CONFIRM_STOCK_ALERT_TEMPLATE = "newsletter/emails/confirm_stock_alert"
STOCK_ALERT_LINKS_PER_HOUR = 3
STOCK_ALERT_TTL = timedelta(days=365)


def subscribe(*, email: str) -> Subscriber:
    """Put the address on the newsletter list, pending until its owner confirms it.

    A confirmation link is emailed, except to an address already confirmed or one sent a
    link in the last RESEND_INTERVAL, so repeated sign-ups cannot flood an inbox; a link
    sent again is the same link.

    Args:
        email: Address typed into the form; case and surrounding spaces do not
            matter.

    Returns:
        The subscriber, confirmed or pending.
    """
    email = email.strip().lower()
    with transaction.atomic():
        subscriber, created = Subscriber.objects.select_for_update().get_or_create(
            email=email, defaults={"token": secrets.token_urlsafe(32)}
        )
        if not created:
            if subscriber.confirmed_at is not None or (
                subscriber.last_updated_at > timezone.now() - RESEND_INTERVAL
            ):
                return subscriber
            subscriber.save(update_fields=["last_updated_at"])
        else:
            logger.info("Newsletter sign-up %s awaits confirmation", subscriber.pk)
        send_email(
            to=email,
            template="newsletter/emails/confirm_subscription",
            context={
                "subscriber": subscriber,
                "expires_at": subscriber.last_updated_at
                + timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS),
            },
        )
    return subscriber


def confirm_subscription(*, token: str) -> Subscriber:
    """Confirm the sign-up a confirmation link points to.

    Args:
        token: Token from the link.

    Returns:
        The subscriber, confirmed.

    Raises:
        SubscriptionLinkInvalidError: when no sign-up has the token, or an
            unconfirmed one was last sent its link more than
            EMAIL_CONFIRMATION_TTL_HOURS ago.
    """
    with transaction.atomic():
        subscriber = Subscriber.objects.select_for_update().filter(token=token).first()
        if subscriber is None:
            raise SubscriptionLinkInvalidError()
        if subscriber.confirmed_at is None:
            if subscriber.last_updated_at < _expiry_cutoff():
                raise SubscriptionLinkInvalidError()
            subscriber.confirmed_at = timezone.now()
            subscriber.save(update_fields=["confirmed_at", "last_updated_at"])
            notify_subscriber_confirmed(subscriber=subscriber)
            logger.info("Newsletter subscriber %s confirmed", subscriber.pk)
    return subscriber


def unsubscribe(*, token: str) -> None:
    """Take the address an unsubscribe link points to off the list and delete it.

    Args:
        token: Token from the link.
    """
    deleted, _ = Subscriber.objects.filter(token=token).delete()
    if deleted:
        logger.info("A newsletter subscriber unsubscribed")


def remove_subscriber(*, email: str) -> None:
    """Take an address off the list and delete it, as its unsubscribe link would.

    Args:
        email: Address to remove; case and surrounding spaces do not matter.
    """
    deleted, _ = Subscriber.objects.filter(email=email.strip().lower()).delete()
    if deleted:
        logger.info("A newsletter subscriber was removed by address")


def delete_unconfirmed_subscribers() -> int:
    """Delete the sign-ups whose link went unopened for too long.

    Returns:
        The number of addresses deleted.
    """
    deleted, _ = Subscriber.objects.filter(
        confirmed_at=None, last_updated_at__lt=_expiry_cutoff()
    ).delete()
    if deleted:
        logger.info("Deleted %s unconfirmed newsletter sign-up(s)", deleted)
    return deleted


def request_stock_alert(
    *, email: str, variant_id: int, is_owner: bool = False
) -> StockAlert:
    """Ask for one email when a sold-out variant can be bought again.

    The alert waits until its owner confirms it through an emailed link, as a
    newsletter sign-up does, unless the address is the signed-in customer's own.
    A link is sent again at most once every RESEND_INTERVAL, and an address gets
    at most STOCK_ALERT_LINKS_PER_HOUR links an hour, whatever the pieces, so the
    form cannot be used to flood someone's inbox; requests for one address take
    turns, so that holds for requests sent at once.

    Args:
        email: Address typed into the form; case and surrounding spaces do not
            matter.
        variant_id: The sold-out variant.
        is_owner: The address is the signed-in customer's own.

    Returns:
        The alert, confirmed or pending.

    Raises:
        StockAlertLimitError: when the address had its links for the hour; a new
            alert is not kept.
    """
    email = email.strip().lower()
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))", [f"stock-alert:{email}"]
            )
        alert, created = StockAlert.objects.select_for_update().get_or_create(
            email=email,
            variant_id=variant_id,
            defaults={"token": secrets.token_urlsafe(32)},
        )
        if alert.confirmed_at is not None:
            return alert
        if is_owner:
            alert.confirmed_at = timezone.now()
            alert.save(update_fields=["confirmed_at", "last_updated_at"])
            logger.info("Stock alert %s confirmed on request", alert.pk)
            return alert
        if not created and alert.last_updated_at > timezone.now() - RESEND_INTERVAL:
            return alert
        if (
            count_sent_recently(
                to=email, template=CONFIRM_STOCK_ALERT_TEMPLATE, minutes=60
            )
            >= STOCK_ALERT_LINKS_PER_HOUR
        ):
            raise StockAlertLimitError()
        if created:
            logger.info("Stock alert %s awaits confirmation", alert.pk)
        else:
            alert.save(update_fields=["last_updated_at"])
        send_email(
            to=email,
            template=CONFIRM_STOCK_ALERT_TEMPLATE,
            context={
                "alert": alert,
                "product": alert.variant.product,
                "expires_at": alert.last_updated_at
                + timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS),
            },
        )
    return alert


def confirm_stock_alert(*, token: str) -> StockAlert:
    """Confirm the alert a confirmation link points to.

    Args:
        token: Token from the link.

    Returns:
        The alert, confirmed.

    Raises:
        StockAlertLinkInvalidError: when no alert has the token, or an
            unconfirmed one was last sent its link more than
            EMAIL_CONFIRMATION_TTL_HOURS ago.
    """
    with transaction.atomic():
        alert = StockAlert.objects.select_for_update().filter(token=token).first()
        if alert is None:
            raise StockAlertLinkInvalidError()
        if alert.confirmed_at is None:
            if alert.last_updated_at < _expiry_cutoff():
                raise StockAlertLinkInvalidError()
            alert.confirmed_at = timezone.now()
            alert.save(update_fields=["confirmed_at", "last_updated_at"])
            logger.info("Stock alert %s confirmed", alert.pk)
    return alert


def send_stock_alert(*, alert: StockAlert) -> bool:
    """Email that the alert's variant is back, then delete the alert.

    Args:
        alert: A confirmed alert whose variant can be bought again; its variant
            and product loaded.

    Returns:
        Whether the email was sent; False when another run already sent it.
    """
    with transaction.atomic():
        deleted, _ = StockAlert.objects.filter(
            pk=alert.pk, confirmed_at__isnull=False
        ).delete()
        if not deleted:
            return False
        send_email(
            to=alert.email,
            template="newsletter/emails/stock_alert",
            context={"variant": alert.variant, "product": alert.variant.product},
        )
    logger.info("Stock alert %s sent for variant %s", alert.pk, alert.variant_id)
    return True


def delete_stale_stock_alerts() -> int:
    """Delete alerts whose link went unopened too long, or that waited a year.

    Returns:
        The number of alerts deleted.
    """
    deleted, _ = StockAlert.objects.filter(
        Q(confirmed_at=None, last_updated_at__lt=_expiry_cutoff())
        | Q(created_at__lt=timezone.now() - STOCK_ALERT_TTL)
    ).delete()
    if deleted:
        logger.info("Deleted %s stale stock alert(s)", deleted)
    return deleted


def _expiry_cutoff() -> datetime:
    """Return the moment before which an unconfirmed sign-up's link has expired."""
    return timezone.now() - timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS)
