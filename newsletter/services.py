import logging
import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from common.emails import normalize_email
from mailer.services import send_email
from newsletter.exceptions import (
    StockAlertLinkInvalidError,
    SubscriptionLinkInvalidError,
)
from newsletter.models import StockAlert, Subscriber

logger = logging.getLogger(__name__)

STOCK_ALERT_TTL = timedelta(days=365)


def subscribe(*, email: str) -> Subscriber:
    """Add an address to the newsletter, pending confirmation by email.

    No email is sent to a confirmed address or within EMAIL_LINK_COOLDOWN_MINUTES of
    the previous one. A resent link keeps its token and restarts its expiry.

    Args:
        email: Address to add; normalized before use.

    Returns:
        The subscriber, confirmed or pending.
    """
    email = normalize_email(email)
    with transaction.atomic():
        subscriber, created = Subscriber.objects.select_for_update().get_or_create(
            email=email, defaults={"token": secrets.token_urlsafe(32)}
        )
        if not created:
            if subscriber.confirmed_at is not None or (
                subscriber.last_updated_at > _cooldown_cutoff()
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
    """Confirm the subscriber with the token. Idempotent.

    Raises:
        SubscriptionLinkInvalidError: when the token is unknown, or the subscriber is
            unconfirmed and the link was last sent more than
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
            logger.info("Newsletter subscriber %s confirmed", subscriber.pk)
    return subscriber


def unsubscribe(*, token: str) -> None:
    """Delete the subscriber with the token; an unknown token is ignored."""
    subscriber = Subscriber.objects.filter(token=token).first()
    if subscriber is not None:
        subscriber_id = subscriber.pk
        subscriber.delete()
        logger.info("Newsletter subscriber %s unsubscribed", subscriber_id)


def remove_subscriber(*, email: str) -> None:
    """Delete the subscriber with the address; an unknown address is ignored.

    Args:
        email: Address to remove; normalized before use.
    """
    subscriber = Subscriber.objects.filter(email=normalize_email(email)).first()
    if subscriber is not None:
        subscriber_id = subscriber.pk
        subscriber.delete()
        logger.info("Newsletter subscriber %s removed by address", subscriber_id)


def delete_unconfirmed_subscribers() -> int:
    """Delete the unconfirmed subscribers whose link has expired.

    Returns:
        The number of subscribers deleted.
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
    """Create an alert for one email when a sold-out variant is available again.

    The alert is pending until confirmed by email, unless is_owner is set. The link is
    resent at most once every EMAIL_LINK_COOLDOWN_MINUTES per address and variant.

    Args:
        email: Address to notify; normalized before use.
        variant_id: The sold-out variant; its stock is not checked.
        is_owner: Whether the address belongs to the signed-in customer, which
            confirms the alert immediately.

    Returns:
        The alert, confirmed or pending.
    """
    email = normalize_email(email)
    with transaction.atomic():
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
        if not created and alert.last_updated_at > _cooldown_cutoff():
            return alert
        if created:
            logger.info("Stock alert %s awaits confirmation", alert.pk)
        else:
            alert.save(update_fields=["last_updated_at"])
        send_email(
            to=email,
            template="newsletter/emails/confirm_stock_alert",
            context={
                "alert": alert,
                "product": alert.variant.product,
                "expires_at": alert.last_updated_at
                + timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS),
            },
        )
    return alert


def confirm_stock_alert(*, token: str) -> StockAlert:
    """Confirm the stock alert with the token. Idempotent.

    Raises:
        StockAlertLinkInvalidError: when the token is unknown, or the alert is
            unconfirmed and the link was last sent more than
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
    """Delete a confirmed alert and queue its back-in-stock email in one transaction.

    The delete guards against concurrent runs sending the email twice.

    Args:
        alert: Confirmed alert whose variant is available again, with variant and
            product loaded.

    Returns:
        Whether the email was queued; False when the alert is already deleted or is
        unconfirmed.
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
    """Delete expired unconfirmed alerts and any alert older than STOCK_ALERT_TTL.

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


def _cooldown_cutoff() -> datetime:
    """Return the time after which a sent link may not be resent yet."""
    return timezone.now() - timedelta(minutes=settings.EMAIL_LINK_COOLDOWN_MINUTES)


def _expiry_cutoff() -> datetime:
    """Return the time before which a sent confirmation link has expired."""
    return timezone.now() - timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS)
