import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from common.emails import normalize_email
from discounts.models import Voucher
from mailer.services import send_email
from newsletter.models import Subscriber

logger = logging.getLogger(__name__)

WELCOME_PREFIX = "WELCOME-"


def issue_welcome_voucher(*, email: str) -> Voucher | None:
    """Create and email a single-use welcome voucher for a confirmed subscriber.

    The voucher takes WELCOME_DISCOUNT_PERCENT off the subtotal, is restricted to the
    address and expires after WELCOME_DISCOUNT_DAYS. Each address gets at most one,
    even after resubscribing; the subscriber row is locked to enforce this.

    Returns:
        The new voucher, or None when the discount is disabled, the address is not a
        confirmed subscriber's, or it already had a welcome voucher.
    """
    percent = settings.WELCOME_DISCOUNT_PERCENT
    email = normalize_email(email)
    if not percent:
        return None
    with transaction.atomic():
        subscriber = (
            Subscriber.objects.select_for_update()
            .filter(email=email, confirmed_at__isnull=False)
            .first()
        )
        if (
            subscriber is None
            or Voucher.objects.filter(
                email=email, code__startswith=WELCOME_PREFIX
            ).exists()
        ):
            return None
        voucher = Voucher.objects.create(
            code=f"{WELCOME_PREFIX}{secrets.token_hex(4).upper()}",
            kind=Voucher.Kind.PERCENT,
            value=percent,
            usage_limit=1,
            email=email,
            ends_at=timezone.now() + timedelta(days=settings.WELCOME_DISCOUNT_DAYS),
        )
        send_email(
            to=email,
            template="discounts/emails/welcome_voucher",
            context={"voucher": voucher, "subscriber": subscriber},
        )
    logger.info("Welcome voucher %s issued to subscriber %s", voucher.pk, subscriber.pk)
    return voucher
