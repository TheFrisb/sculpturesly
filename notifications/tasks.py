import logging
from datetime import datetime, timedelta
from typing import Any
from urllib.error import HTTPError

from django.core.cache import cache
from django.tasks import task
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from notifications import services
from notifications.discord import DiscordRateLimitedError, send_message
from orders.models import Order
from payments.models import Payment

logger = logging.getLogger(__name__)

PAUSE_KEY = "notifications:discord-paused-until"
MAX_ATTEMPTS = 5
RETRY_SECONDS = 60
MIN_PAUSE_SECONDS = 1.0
SERVER_ERROR = 500


@task
def send_discord_message_task(payload: dict[str, Any], attempt: int = 1) -> None:
    """Call send_message, and queue the message again when it could not go out.

    While Discord's rate limit is in force, from a 429 or a spent allowance, this
    message and those behind it wait until the limit resets, without using up an
    attempt. An unreachable Discord or a server error is tried again after
    RETRY_SECONDS times the attempt, up to MAX_ATTEMPTS. A message Discord rejects,
    or one out of attempts, is logged as a warning and dropped.
    """
    paused_until = cache.get(PAUSE_KEY)
    if paused_until and paused_until > timezone.now():
        _enqueue_later(payload=payload, attempt=attempt, run_after=paused_until)
        return
    try:
        pause = send_message(payload=payload)
    except DiscordRateLimitedError as exc:
        run_after = _pause(seconds=exc.retry_after)
        _enqueue_later(payload=payload, attempt=attempt, run_after=run_after)
    except OSError as exc:
        is_rejected = isinstance(exc, HTTPError) and exc.code < SERVER_ERROR
        if is_rejected or attempt >= MAX_ATTEMPTS:
            logger.warning("Discord message dropped on attempt %s: %s", attempt, exc)
            return
        _enqueue_later(
            payload=payload,
            attempt=attempt + 1,
            run_after=timezone.now() + timedelta(seconds=RETRY_SECONDS * attempt),
        )
    else:
        if pause:
            _pause(seconds=pause)


@task
def post_order_paid_task(order_id: int) -> None:
    """Call post_order_paid for the order with this id."""
    services.post_order_paid(order=Order.objects.get(pk=order_id))


@task
def post_payment_problem_task(payment_id: int, status: str) -> None:
    """Call post_payment_problem for the payment with this id."""
    services.post_payment_problem(
        payment=Payment.objects.select_related("order").get(pk=payment_id),
        status=status,
    )


@task
def post_payment_disputed_task(payment_id: int, status: str, reason: str) -> None:
    """Call post_payment_disputed for the payment with this id."""
    services.post_payment_disputed(
        payment=Payment.objects.select_related("order").get(pk=payment_id),
        status=status,
        reason=reason,
    )


@db_periodic_task(crontab(hour="6", minute="0"))
def send_daily_summary_task() -> None:
    """Call notify_daily_summary for yesterday every morning at 06:00 UTC."""
    services.notify_daily_summary(day=timezone.localdate() - timedelta(days=1))


def _pause(*, seconds: float) -> datetime:
    """Hold every Discord message for seconds, and return when the hold ends."""
    seconds = max(seconds, MIN_PAUSE_SECONDS)
    until = timezone.now() + timedelta(seconds=seconds)
    cache.set(PAUSE_KEY, until, timeout=seconds)
    return until


def _enqueue_later(
    *, payload: dict[str, Any], attempt: int, run_after: datetime
) -> None:
    """Queue the message to be sent at run_after."""
    send_discord_message_task.using(run_after=run_after).enqueue(
        payload=payload, attempt=attempt
    )
