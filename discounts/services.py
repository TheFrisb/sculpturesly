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
    """Email a newly confirmed subscriber a one-use code for their next order.

    The code takes WELCOME_DISCOUNT_PERCENT off the pieces, holds only for orders
    placed with the address and ends after WELCOME_DISCOUNT_DAYS. An address gets
    one welcome code ever, so leaving the list and joining again gives none.

    Args:
        email: The subscriber's address.

    Returns:
        The new voucher, or None when the discount is switched off, the address
        is not a confirmed subscriber's, or it already had a welcome code.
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
