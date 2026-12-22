import logging
from decimal import Decimal
from typing import Any

from django.tasks import Task, task
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from analytics import services
from analytics.conversions import ConversionEvent
from common.http import OutboundError
from common.tasks import enqueue_retry, error_note
from orders.models import Order

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 8


@task
def capture_purchase_task(order_id: int, attempt: int = 1) -> None:
    """Call capture_purchase for an order id, up to MAX_ATTEMPTS times."""
    try:
        with error_note(order_id=order_id):
            services.capture_purchase(order=Order.objects.get(pk=order_id))
    except OSError as exc:
        _retry(capture_purchase_task, exc=exc, attempt=attempt, order_id=order_id)


@task
def capture_order_placed_task(order_id: int, attempt: int = 1) -> None:
    """Call capture_order_placed for an order id, up to MAX_ATTEMPTS times."""
    try:
        with error_note(order_id=order_id):
            services.capture_order_placed(order=Order.objects.get(pk=order_id))
    except OSError as exc:
        _retry(capture_order_placed_task, exc=exc, attempt=attempt, order_id=order_id)


@task
def report_purchase_task(order_id: int, platform: str, attempt: int = 1) -> None:
    """Call report_purchase for an order id and a platform, up to MAX_ATTEMPTS times."""
    try:
        with error_note(order_id=order_id, platform=platform):
            services.report_purchase(
                order=Order.objects.get(pk=order_id), platform=platform
            )
    except OSError as exc:
        _retry(
            report_purchase_task,
            exc=exc,
            attempt=attempt,
            order_id=order_id,
            platform=platform,
        )


@task
def capture_refund_task(
    order_id: int, amount: str, total_refunded: str, attempt: int = 1
) -> None:
    """Call capture_refund for an order id, up to MAX_ATTEMPTS times.

    Args:
        amount: Decimal as a string.
        total_refunded: Decimal as a string.
    """
    try:
        with error_note(order_id=order_id):
            services.capture_refund(
                order=Order.objects.get(pk=order_id),
                amount=Decimal(amount),
                total_refunded=Decimal(total_refunded),
            )
    except OSError as exc:
        _retry(
            capture_refund_task,
            exc=exc,
            attempt=attempt,
            order_id=order_id,
            amount=amount,
            total_refunded=total_refunded,
        )


@task
def send_conversion_task(platform: str, event: dict[str, Any]) -> None:
    """Rebuild the ConversionEvent and call send_conversion, without retries.

    Args:
        platform: A key of services.SENDERS.
        event: Output of ConversionEvent.to_payload; the event has no database row.
    """
    with error_note(platform=platform, event=event["name"], id=event["id"]):
        services.send_conversion(
            platform=platform, event=ConversionEvent.from_payload(event)
        )


@db_periodic_task(crontab(minute="40"))
def report_due_purchases_task() -> None:
    """Call report_due_purchases hourly at minute 40."""
    services.report_due_purchases()


def _retry(task_: Task, *, exc: OSError, attempt: int, **kwargs: Any) -> None:
    """Requeue task_ with backoff, or log it as dropped.

    Drops a non-transient OutboundError and a task on its last attempt.
    """
    is_refused = isinstance(exc, OutboundError) and not exc.is_transient
    ids = " ".join(f"{key}={value}" for key, value in kwargs.items() if key != "amount")
    if not is_refused and enqueue_retry(
        task_, attempt=attempt, max_attempts=MAX_ATTEMPTS, **kwargs
    ):
        logger.warning(
            "%s failed on attempt %s (%s), tried again: %s",
            task_.name,
            attempt,
            ids,
            exc,
        )
        return
    logger.error("%s dropped on attempt %s (%s): %s", task_.name, attempt, ids, exc)
