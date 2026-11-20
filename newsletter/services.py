import secrets
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from mailer.services import send_email
from newsletter.exceptions import SubscriptionLinkInvalidError
from newsletter.models import Subscriber

RESEND_INTERVAL = timedelta(minutes=10)


def subscribe(*, email: str) -> Subscriber:
    """Put the address on the newsletter list, pending until its owner confirms it.

    Use for the sign-up forms. A confirmation link is emailed, except to an address
    already confirmed or one sent a link in the last RESEND_INTERVAL, so repeated
    sign-ups cannot flood an inbox; a link sent again is the same link.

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

    Use when the link from the confirmation email is opened; opening it again
    changes nothing.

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
    return subscriber


def unsubscribe(*, token: str) -> None:
    """Take the address an unsubscribe link points to off the list and delete it.

    Use when its owner confirms on the unsubscribe page; a token that matches
    nothing changes nothing, so asking twice is harmless.

    Args:
        token: Token from the link.
    """
    Subscriber.objects.filter(token=token).delete()


def delete_unconfirmed_subscribers() -> int:
    """Delete the sign-ups whose link went unopened for too long.

    Use from delete_unconfirmed_subscribers_task once a day, so an address nobody
    confirmed within EMAIL_CONFIRMATION_TTL_HOURS is not kept.

    Returns:
        The number of addresses deleted.
    """
    deleted, _ = Subscriber.objects.filter(
        confirmed_at=None, last_updated_at__lt=_expiry_cutoff()
    ).delete()
    return deleted


def _expiry_cutoff() -> datetime:
    """Return the moment before which an unconfirmed sign-up's link has expired."""
    return timezone.now() - timedelta(hours=settings.EMAIL_CONFIRMATION_TTL_HOURS)
