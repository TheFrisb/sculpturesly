import logging
from datetime import datetime, timedelta
from typing import Any
from urllib.error import HTTPError

from django.core.cache import cache
from django.tasks import task
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from common.http import SERVER_ERROR
from common.tasks import enqueue_retry, error_note
from notifications import services
from notifications.discord import DiscordRateLimitedError, send_message
from orders.models import Order
from payments.models import Payment

logger = logging.getLogger(__name__)

PAUSE_KEY = "notifications:discord-paused-until"
MAX_ATTEMPTS = 5
MIN_PAUSE_SECONDS = 1.0


@task
def send_discord_message_task(payload: dict[str, Any], attempt: int = 1) -> None:
    """Send a Discord message, requeueing it on rate limits and transient failures.

    A rate limit pauses all messages until it resets and does not count as an attempt.
    Connection and server errors are retried up to MAX_ATTEMPTS. A rejected message, or
    one out of attempts, is logged and dropped.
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
        if is_rejected or not enqueue_retry(
            send_discord_message_task,
            attempt=attempt,
            max_attempts=MAX_ATTEMPTS,
            payload=payload,
        ):
            logger.warning("Discord message dropped on attempt %s: %s", attempt, exc)
    else:
        if pause:
            _pause(seconds=pause)


@task
def post_order_paid_task(order_id: int) -> None:
    """Call post_order_paid for the order with this id."""
    with error_note(order_id=order_id):
        services.post_order_paid(order=Order.objects.get(pk=order_id))


@task
def post_payment_problem_task(payment_id: int, status: str) -> None:
    """Call post_payment_problem for the payment with this id."""
    with error_note(payment_id=payment_id):
        services.post_payment_problem(
            payment=Payment.objects.select_related("order").get(pk=payment_id),
            status=status,
        )


@task
def post_payment_disputed_task(payment_id: int, status: str, reason: str) -> None:
    """Call post_payment_disputed for the payment with this id."""
    with error_note(payment_id=payment_id):
        services.post_payment_disputed(
            payment=Payment.objects.select_related("order").get(pk=payment_id),
            status=status,
            reason=reason,
        )


@db_periodic_task(crontab(hour="6", minute="0"))
def send_daily_summary_task() -> None:
    """Call notify_daily_summary for the previous day, daily at 06:00 UTC."""
    services.notify_daily_summary(day=timezone.localdate() - timedelta(days=1))


def _pause(*, seconds: float) -> datetime:
    """Pause all Discord messages for seconds and return when the pause ends."""
    seconds = max(seconds, MIN_PAUSE_SECONDS)
    until = timezone.now() + timedelta(seconds=seconds)
    cache.set(PAUSE_KEY, until, timeout=seconds)
    return until


def _enqueue_later(
    *, payload: dict[str, Any], attempt: int, run_after: datetime
) -> None:
    send_discord_message_task.using(run_after=run_after).enqueue(
        payload=payload, attempt=attempt
    )
